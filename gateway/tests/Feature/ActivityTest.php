<?php

namespace Tests\Feature;

use App\Support\ActivityLog;
use App\Support\Jwt;
use Illuminate\Http\UploadedFile;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class ActivityTest extends TestCase
{
    private function events(string $user): array
    {
        return DB::table('activity_event')->where('username', $user)->orderBy('id')->get()->all();
    }

    public function test_pages_views_analyses_downloads_and_uploads_are_recorded_per_user(): void
    {
        Http::fake([
            'engine.test/api/reports/alerts.pdf' => Http::response('%PDF-1.7 report', 200, ['Content-Type' => 'application/pdf',
                'Content-Disposition' => 'attachment; filename="cellguard-alerts.pdf"']),
            'engine.test/*' => Http::response(['ok' => true], 200),
        ]);
        $h = $this->as('analyst');
        $this->postJson('/api/activity/view', ['page' => '/signal', 'title' => 'Signal Analytics'], $h)->assertOk();
        $this->getJson('/api/signal/cells/17/measurements?metric=RSRP', $h)->assertOk();
        $this->postJson('/api/crypto/encrypt', ['plaintext' => 'top secret', 'algorithm' => 'AES-256-GCM', 'key_hex' => 'ab'], $h)->assertOk();
        $this->get('/api/reports/alerts.pdf', $h)->assertOk();
        $this->post('/api/spectrum/captures/upload', ['label' => 'rx1',
            'file' => UploadedFile::fake()->createWithContent('rx1.cf32', 'IQDATA')], $h)->assertOk();
        $this->getJson('/api/alerts/stats', $h + ['X-CG-Poll' => '1'])->assertOk(); // poll: not logged

        $ev = $this->events('analyst');
        $this->assertSame(['page', 'view', 'analyze', 'download', 'upload'], array_column($ev, 'category'));
        $this->assertSame(['Signal Analytics', 'Signal Analytics', 'Encryption Center', 'Reports', 'Frequency Monitor'],
            array_column($ev, 'module'));
        $this->assertSame('/signal', $ev[0]->path);
        $this->assertSame('GET /api/signal/cells/{id}/measurements', $ev[1]->action);
        $this->assertStringContainsString('"ids":[17]', $ev[1]->detail);
        $this->assertStringContainsString('"metric":"RSRP"', $ev[1]->detail);
        // secrets never stored
        $this->assertStringNotContainsString('top secret', $ev[2]->detail);
        $this->assertStringContainsString('"plaintext":"[redacted]"', $ev[2]->detail);
        $this->assertStringContainsString('"key_hex":"[redacted]"', $ev[2]->detail);
        $this->assertStringContainsString('"algorithm":"AES-256-GCM"', $ev[2]->detail);
        // download: name, size and SHA-256 of exactly the bytes sent
        $this->assertSame('cellguard-alerts.pdf', $ev[3]->filename);
        $this->assertSame(strlen('%PDF-1.7 report'), (int) $ev[3]->bytes);
        $this->assertSame(hash('sha256', '%PDF-1.7 report'), $ev[3]->content_sha256);
        $this->assertSame(hash('sha256', 'IQDATA'), $ev[4]->content_sha256);
        $this->assertSame('rx1.cf32', $ev[4]->filename);
        $this->assertSame('analyst', $ev[0]->role);
        $this->assertTrue(ActivityLog::verify()['valid']);
        $p = DB::table('user_presence')->where('username', 'analyst')->first();
        $this->assertSame('/signal', $p->last_page);
    }

    public function test_login_logout_and_denials_are_recorded_and_logout_revokes_tokens(): void
    {
        $this->postJson('/api/auth/login', ['username' => 'viewer', 'password' => 'wrong'])->assertStatus(401);
        $tok = $this->postJson('/api/auth/login', ['username' => 'viewer', 'password' => self::PASSWORD])->assertOk()->json('access_token');
        $h = ['Authorization' => 'Bearer '.$tok, 'Accept' => 'application/json'];
        $this->getJson('/api/admin/users', $h)->assertStatus(403);
        $this->postJson('/api/auth/logout', [], $h)->assertOk();
        $this->getJson('/api/auth/me', $h)->assertStatus(401)->assertJson(['detail' => 'Signed out; sign in again']);
        $cats = array_column($this->events('viewer'), 'category');
        $this->assertSame(['denied', 'login', 'denied', 'logout', 'denied'], array_slice($cats, 0, 5));
        $p = DB::table('user_presence')->where('username', 'viewer')->first();
        $this->assertNotNull($p->last_login_utc);
        $this->assertNotNull($p->last_logout_utc);
        // a fresh sign-in immediately afterwards works again (millisecond issue time)
        usleep(5000);
        $tok2 = $this->postJson('/api/auth/login', ['username' => 'viewer', 'password' => self::PASSWORD])->assertOk()->json('access_token');
        $this->getJson('/api/auth/me', ['Authorization' => 'Bearer '.$tok2, 'Accept' => 'application/json'])->assertOk();
    }

    public function test_admin_review_endpoints_filters_summary_export_and_rbac(): void
    {
        Http::fake(['engine.test/*' => Http::response(['ok' => true], 200)]);
        foreach (['analyst', 'investigator'] as $u) {
            $this->postJson('/api/activity/view', ['page' => '/forensics'], $this->as($u))->assertOk();
            $this->postJson('/api/localization/scenario', ['kind' => 'jammer'], $this->as($u))->assertOk();
        }
        foreach (['viewer', 'analyst', 'investigator'] as $role) {
            $this->getJson('/api/admin/activity', $this->as($role))->assertStatus(403);
            $this->getJson('/api/admin/activity/summary', $this->as($role))->assertStatus(403);
        }
        $a = $this->as('admin');
        $all = $this->getJson('/api/admin/activity?username=investigator', $a)->assertOk()->json();
        $this->assertSame(4, $all['total']); // incl. the two refused admin requests above
        $this->assertSame(['denied', 'denied', 'analyze', 'page'], array_column($all['items'], 'category'));
        $this->assertSame(1, $this->getJson('/api/admin/activity?username=analyst&category=analyze', $a)->json('total'));
        $this->assertSame(2, $this->getJson('/api/admin/activity?q=Digital%20Forensics', $a)->json('total'));
        $s = $this->getJson('/api/admin/activity/summary', $a)->assertOk()->json();
        $inv = collect($s['users'])->firstWhere('username', 'investigator');
        $this->assertEquals(['page' => 1, 'analyze' => 1, 'denied' => 2], $inv['counts_total']);
        $this->assertTrue($inv['online']);
        $this->assertFalse(collect($s['users'])->firstWhere('username', 'viewer')['online']);
        $this->assertSame('denied', $inv['last_action']['category']);
        $csv = $this->get('/api/admin/activity/export.csv?username=analyst', $a)->assertOk();
        $lines = array_filter(explode("\n", $csv->getContent()));
        $this->assertCount(5, $lines); // header + page, analyze and two refused admin requests
        $this->assertStringStartsWith('id,timestamp_utc,username', $lines[0]);
        $this->assertTrue($this->getJson('/api/admin/activity/verify', $a)->json('valid'));
        // the export itself is a recorded download by the admin
        $dl = DB::table('activity_event')->where('username', 'admin')->where('category', 'download')->first();
        $this->assertSame(hash('sha256', $csv->getContent()), $dl->content_sha256);
    }

    public function test_chain_detects_tampering_and_deletion(): void
    {
        foreach (['/', '/map', '/alerts'] as $p) {
            $this->postJson('/api/activity/view', ['page' => $p], $this->as('analyst'))->assertOk();
        }
        $this->assertTrue(ActivityLog::verify()['valid']);
        $id = DB::table('activity_event')->orderBy('id')->skip(1)->value('id');
        DB::table('activity_event')->where('id', $id)->update(['module' => 'Overview']);
        $this->assertSame(['valid' => false, 'broken_at_id' => $id, 'checked' => 2], ActivityLog::verify());
        DB::table('activity_event')->where('id', $id)->update(['module' => 'Cellular Tower Map']);
        $this->assertTrue(ActivityLog::verify()['valid']);
        DB::table('activity_event')->where('id', $id)->delete();
        $this->assertFalse(ActivityLog::verify()['valid']);
    }

    public function test_page_beacon_validates_input_and_device_ingest_is_forwarded_without_user(): void
    {
        $this->postJson('/api/activity/view', ['page' => 'javascript:alert(1)'], $this->as('viewer'))->assertStatus(422);
        Http::fake(['engine.test/*' => Http::response(['accepted' => 1], 200)]);
        $this->postJson('/api/live/ingest/cells', ['observations' => []], ['X-Device-Token' => 'cgd_abc'])->assertOk();
        Http::assertSent(fn ($r) => $r->url() === 'http://engine.test/api/live/ingest/cells' && $r->hasHeader('X-Device-Token', 'cgd_abc')
            && $r->hasHeader('X-Gateway-Token', 'gw-test-token') && ! $r->hasHeader('Authorization'));
        $this->postJson('/api/live/ingest/other', [], ['X-Device-Token' => 'cgd_abc'])->assertStatus(401);
        $this->assertSame(0, DB::table('activity_event')->where('path', 'like', '/api/live/ingest/%')->count());
    }

    public function test_redaction_bounds_values(): void
    {
        $r = ActivityLog::redact(['password' => 'x', 'n' => 3, 'long' => str_repeat('a', 300), 'list' => range(1, 50),
            'nested' => ['api_key' => 'k', 'ok' => 1.5]]);
        $this->assertSame('[redacted]', $r->password);
        $this->assertSame(120, mb_strlen($r->long));
        $this->assertSame('[50 items]', $r->list);
        $this->assertSame('[redacted]', $r->nested->api_key);
        $this->assertSame(1.5, $r->nested->ok);
        $this->assertNotEmpty(Jwt::issue('a', 'viewer'));
    }
}
