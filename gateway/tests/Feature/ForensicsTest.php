<?php

namespace Tests\Feature;

use App\Support\Alerts;
use App\Support\HashChain;
use Illuminate\Http\UploadedFile;
use Illuminate\Support\Facades\DB;
use Tests\TestCase;

class ForensicsTest extends TestCase
{
    private function newCase(): array
    {
        return $this->postJson('/api/forensics/cases', ['title' => 'Rogue cell near site 17', 'purpose' => 'Training exercise',
            'authorization_ref' => 'LAB-AUTH-001', 'scope' => 'Synthetic telemetry only'], $this->as('investigator'))
            ->assertOk()->json();
    }

    public function test_case_lifecycle_and_rbac(): void
    {
        $this->postJson('/api/forensics/cases', ['title' => 'x'], $this->as('analyst'))->assertStatus(403);
        $c = $this->newCase();
        $this->assertMatchesRegularExpression('/^CG-\d{4}-0001$/', $c['case_number']);
        $this->assertSame([], $c['evidence']);
        $this->postJson("/api/forensics/cases/{$c['id']}/notes", ['text' => 'Initial triage'], $this->as('investigator'))->assertOk();
        $this->patchJson("/api/forensics/cases/{$c['id']}", ['status' => 'under_review'], $this->as('investigator'))->assertOk();
        $alert = DB::table('alert')->orderByDesc('id')->first();
        $this->assertSame(['FORENSICS', 'low', $c['id']], [$alert->category, $alert->severity, (int) $alert->case_id]);
        $full = $this->getJson("/api/forensics/cases/{$c['id']}", $this->as('viewer'))->assertOk()->json();
        $this->assertSame('Initial triage', $full['notes'][0]['text']);
        $this->assertCount(1, $full['alerts']);
        $this->assertCount(1, $this->getJson('/api/forensics/cases', $this->as('viewer'))->json());
    }

    public function test_evidence_acquisition_verification_and_tamper_alert(): void
    {
        $c = $this->newCase();
        $bytes = "capture-bytes\x00\x01\x02 ".str_repeat('A', 1000);
        $e = $this->post("/api/forensics/cases/{$c['id']}/evidence", [
            'file' => UploadedFile::fake()->createWithContent('../../etc/capture 1.pcap', $bytes),
            'description' => 'Synthetic capture', 'source' => 'Lab digital twin', 'collection_method' => 'upload',
        ], $this->as('investigator'))->assertOk()->json();
        $this->assertSame(hash('sha256', $bytes), $e['sha256']);
        $this->assertSame($c['case_number'].'-E001', $e['evidence_number']);
        $this->assertSame('CELLGUARD gateway (Laravel) '.config('cellguard.version'), $e['tool']);
        $path = DB::table('evidence_item')->where('id', $e['id'])->value('file_uri');
        $this->assertSame($this->evidenceDir.'/'.$c['case_number'].'/'.$c['case_number'].'-E001__capture1.pcap', $path,
            'path traversal characters stripped from the stored filename');
        $this->assertSame(0440, fileperms($path) & 0777);

        $v = $this->postJson("/api/forensics/evidence/{$e['id']}/verify", [], $this->as('investigator'))->assertOk()->json();
        $this->assertTrue($v['match']);
        $this->assertTrue($v['read_only']);
        $this->assertTrue($v['custody_chain']['valid']);
        $this->assertSame(2, $v['custody_chain']['events']);

        chmod($path, 0640);
        file_put_contents($path, 'tampered');
        $v = $this->postJson("/api/forensics/evidence/{$e['id']}/verify", [], $this->as('investigator'))->json();
        $this->assertFalse($v['match']);
        $alert = DB::table('alert')->orderByDesc('id')->first();
        $this->assertSame(['FORENSICS', 'critical'], [$alert->category, $alert->severity]);
        $cust = $this->getJson("/api/forensics/evidence/{$e['id']}/custody", $this->as('viewer'))->json();
        $this->assertSame(['acquired', 'verified', 'verified'], array_column($cust['events'], 'action'));
        $this->assertSame('MISMATCH', $cust['events'][2]['notes']);
        $this->assertTrue($cust['chain']['valid']);

        DB::table('custody_event')->where('id', $cust['events'][1]['id'])->update(['notes' => 'edited']);
        $this->assertFalse(HashChain::verifyCustody($e['id'])['valid']);
        $this->assertTrue(HashChain::verifyAudit()['valid']);
    }

    public function test_evidence_from_alert_and_closed_case(): void
    {
        $c = $this->newCase();
        $aid = Alerts::create(['category' => 'RF_ANOMALY', 'severity' => 'high', 'title' => 'SINR collapse', 'explanation' => 'x',
            'detector' => 'rules', 'detector_version' => '1', 'score' => 7.5, 'telemetry' => ['sinr_db' => -3.25]]);
        $e = $this->postJson("/api/forensics/cases/{$c['id']}/evidence/from-alert/$aid", [], $this->as('investigator'))->assertOk()->json();
        $this->assertSame("alert-$aid.json", $e['original_filename']);
        $snap = json_decode(file_get_contents(DB::table('evidence_item')->find($e['id'])->file_uri), true);
        $this->assertSame(-3.25, $snap['telemetry']['sinr_db']);
        $this->assertSame($c['id'], (int) DB::table('alert')->find($aid)->case_id);
        $this->postJson("/api/forensics/cases/{$c['id']}/evidence/from-alert/999", [], $this->as('investigator'))->assertStatus(404);

        $this->patchJson("/api/forensics/cases/{$c['id']}", ['status' => 'closed'], $this->as('investigator'))->assertOk();
        $this->post("/api/forensics/cases/{$c['id']}/evidence", ['file' => UploadedFile::fake()->createWithContent('a.bin', 'x'),
            'description' => 'late', 'source' => 'lab', 'collection_method' => 'upload'], $this->as('investigator'))->assertStatus(409);
    }
}
