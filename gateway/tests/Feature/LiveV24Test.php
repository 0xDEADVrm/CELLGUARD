<?php

namespace Tests\Feature;

use App\Support\Alerts;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

/** v2.4: heartbeat route, per-device ingest rate limit, raw-record preservation in alert evidence, new modules. */
class LiveV24Test extends TestCase
{
    public function test_heartbeat_is_forwarded_and_ingest_is_rate_limited_per_device(): void
    {
        config(['cellguard.ingest_rate_limit_per_minute' => 3]);
        Http::fake(['engine.test/*' => Http::response(['server_time' => '2026-12-12T00:00:00Z'], 200)]);
        $this->postJson('/api/live/ingest/heartbeat', ['queue_depth' => 1], ['X-Device-Token' => 'cgd_hb'])->assertOk();
        Http::assertSent(fn ($r) => $r->url() === 'http://engine.test/api/live/ingest/heartbeat' && $r->hasHeader('X-Device-Token', 'cgd_hb'));
        for ($i = 0; $i < 2; $i++) {
            $this->postJson('/api/live/ingest/cells', ['observations' => []], ['X-Device-Token' => 'cgd_hb'])->assertOk();
        }
        $r = $this->postJson('/api/live/ingest/cells', ['observations' => []], ['X-Device-Token' => 'cgd_hb'])->assertStatus(429);
        $this->assertNotEmpty($r->headers->get('Retry-After'));
        $this->assertStringContainsString('queued data is kept', $r->json('detail'));
        // another device has its own budget
        $this->postJson('/api/live/ingest/cells', ['observations' => []], ['X-Device-Token' => 'cgd_other'])->assertOk();
    }

    public function test_evidence_from_live_alert_preserves_raw_record_and_original_timestamps(): void
    {
        DB::table('live_device')->insert(['id' => 5, 'name' => 'Phone', 'kind' => 'phone', 'token_sha256' => str_repeat('b', 64),
            'token_hint' => 'cgd_x', 'authorization_ref' => 'own', 'owner' => 'admin', 'notes' => '', 'is_active' => 1,
            'created_at' => '2026-12-12 05:00:00', 'records_received' => 1]);
        $payload = '{"event_id":"evt-0001","rat":"4G"}';
        $rid = DB::table('live_raw_record')->insertGetId(['device_id' => 5, 'event_id' => 'evt-0001', 'payload' => $payload,
            'sha256' => hash('sha256', $payload), 'received_at' => '2026-12-12 05:00:01']);
        $oid = DB::table('live_cell_observation')->insertGetId(['device_id' => 5, 'observed_at' => '2026-12-12 04:59:58',
            'received_at' => '2026-12-12 05:00:01', 'rat' => '4G', 'registered' => 1, 'event_id' => 'evt-0001', 'seq' => 1,
            'measurement_source' => 'live', 'location_source' => 'gps', 'raw_record_id' => $rid]);
        $aid = Alerts::create(['category' => 'NETWORK_IDENTITY', 'severity' => 'low', 'title' => 'x', 'explanation' => 'x',
            'detector' => 'live:unknown_cell', 'detector_version' => '2.4.0', 'telemetry' => ['observation_id' => $oid],
            'evidence_refs' => [['type' => 'live_cell_observation', 'id' => $oid],
                ['type' => 'live_raw_record', 'id' => $rid, 'sha256' => hash('sha256', $payload)]]]);
        $c = $this->postJson('/api/forensics/cases', ['title' => 'Live alert case', 'purpose' => 'review',
            'authorization_ref' => 'own device', 'scope' => 'test handset'], $this->as('investigator'))->assertOk()->json();
        $e = $this->postJson("/api/forensics/cases/{$c['id']}/evidence/from-alert/$aid", [], $this->as('investigator'))->assertOk()->json();
        $snap = json_decode(file_get_contents(DB::table('evidence_item')->find($e['id'])->file_uri), true);
        $this->assertSame($payload, $snap['raw_records'][0]['payload']);
        $this->assertSame(hash('sha256', $payload), $snap['raw_records'][0]['sha256']);
        $this->assertSame('2026-12-12T04:59:58Z', $snap['observations'][0]['observed_at_device']);
        $this->assertSame('2026-12-12T05:00:01Z', $snap['observations'][0]['received_at_server']);
    }

    public function test_field_api_is_forwarded_and_recorded_as_its_own_module(): void
    {
        Http::fake(['engine.test/*' => Http::response(['items' => []], 200)]);
        $this->getJson('/api/field/baselines', $this->as('viewer'))->assertOk();
        $this->assertSame('Field Validation', DB::table('activity_event')->where('path', '/api/field/baselines')->value('module'));
        $this->postJson('/api/activity/view', ['page' => '/field'], $this->as('viewer'))->assertOk();
        $this->assertSame('Field Validation', DB::table('activity_event')->where('category', 'page')->orderByDesc('id')->value('module'));
    }
}
