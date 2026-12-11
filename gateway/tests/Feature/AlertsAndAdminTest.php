<?php

namespace Tests\Feature;

use App\Support\Alerts;
use App\Support\HashChain;
use Illuminate\Support\Facades\DB;
use Tests\TestCase;

class AlertsAndAdminTest extends TestCase
{
    private function seedAlerts(): array
    {
        $ids = [];
        foreach ([['RF_ANOMALY', 'high', 0.875], ['CERTIFICATE', 'critical', null], ['RF_ANOMALY', 'low', 1.0]] as [$c, $s, $score]) {
            $ids[] = Alerts::create(['category' => $c, 'severity' => $s, 'title' => "$c $s", 'explanation' => 'test',
                'detector' => 'unit', 'detector_version' => '1', 'score' => $score,
                'telemetry' => ['rsrp_dbm' => -101.5, 'cell' => 'SYN/1'], 'evidence_refs' => ['capture:1']]);
        }

        return $ids;
    }

    public function test_list_filter_stats_and_shape(): void
    {
        $this->seedAlerts();
        $r = $this->getJson('/api/alerts?category=RF_ANOMALY&severity=high,low', $this->as('viewer'))->assertOk();
        $this->assertSame(2, $r->json('total'));
        $a = $r->json('items.0');
        $this->assertSame('UNCLASSIFIED_OBSERVATION', $a['classification']);
        $this->assertSame(['rsrp_dbm' => -101.5, 'cell' => 'SYN/1'], $a['telemetry']);
        $this->assertMatchesRegularExpression('/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?Z$/', $a['created_at']);
        $s = $this->getJson('/api/alerts/stats', $this->as('viewer'))->assertOk()->json();
        $this->assertSame(3, $s['total']);
        $this->assertSame(['critical' => 1, 'high' => 1, 'medium' => 0, 'low' => 1], $s['by_severity']);
        $this->assertSame(['CERTIFICATE' => 1, 'RF_ANOMALY' => 2], $s['by_category']);
        $this->getJson('/api/alerts/999', $this->as('viewer'))->assertStatus(404)->assertExactJson(['detail' => 'alert not found']);
    }

    public function test_disposition_sets_classification_and_requires_analyst(): void
    {
        [$id] = $this->seedAlerts();
        $this->patchJson("/api/alerts/$id", ['status' => 'acknowledged'], $this->as('viewer'))->assertStatus(403);
        $this->patchJson("/api/alerts/$id", ['disposition' => 'pwned'], $this->as('analyst'))->assertStatus(422);
        $this->patchJson("/api/alerts/$id", ['disposition' => 'confirmed_incident', 'analyst_note' => 'verified on site'],
            $this->as('analyst'))->assertOk()->assertJsonPath('classification', 'CONFIRMED_INCIDENT');
        $this->patchJson("/api/alerts/$id", ['disposition' => 'benign'], $this->as('analyst'))
            ->assertJsonPath('classification', 'BENIGN_OR_FALSE_POSITIVE');
        $this->patchJson("/api/alerts/$id", ['disposition' => 'needs_more_data'], $this->as('analyst'))
            ->assertJsonPath('classification', 'SUSPICIOUS_OBSERVATION');
        $this->assertTrue(HashChain::verifyAudit()['valid']);
    }

    public function test_user_admin_and_audit_tamper_detection(): void
    {
        $this->getJson('/api/admin/users', $this->as('investigator'))->assertStatus(403);
        $this->postJson('/api/admin/users', ['username' => 'new.user', 'password' => 'short', 'role' => 'analyst'],
            $this->as('admin'))->assertStatus(422);
        $id = $this->postJson('/api/admin/users', ['username' => 'new.user', 'password' => 'A-long-password-1', 'role' => 'analyst'],
            $this->as('admin'))->assertOk()->json('id');
        $this->assertStringStartsWith('$argon2id$v=19$m=65536,t=4,p=1$', DB::table('app_user')->where('id', $id)->value('password_hash'));
        $this->postJson('/api/admin/users', ['username' => 'new.user', 'password' => 'A-long-password-1', 'role' => 'analyst'],
            $this->as('admin'))->assertStatus(409);
        $this->patchJson("/api/admin/users/$id", ['is_active' => false], $this->as('admin'))->assertOk()->assertJsonPath('is_active', false);
        $adminId = DB::table('app_user')->where('username', 'admin')->value('id');
        $this->patchJson("/api/admin/users/$adminId", ['role' => 'viewer'], $this->as('admin'))->assertStatus(400);

        $audit = $this->getJson('/api/admin/audit', $this->as('admin'))->assertOk()->json();
        $this->assertTrue($audit['chain']['valid']);
        $this->assertSame('update_user', $audit['events'][0]['action']);
        $this->assertSame(['is_active' => false], $audit['events'][0]['detail']);

        DB::table('audit_event')->where('action', 'create_user')->update(['detail' => '{"role":"admin"}']); // tamper
        $chain = $this->getJson('/api/admin/audit', $this->as('admin'))->json('chain');
        $this->assertFalse($chain['valid']);
        $this->assertSame((int) DB::table('audit_event')->where('action', 'create_user')->value('id'), $chain['broken_at_id']);
    }
}
