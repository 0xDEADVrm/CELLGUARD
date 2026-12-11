<?php

namespace Tests\Feature;

use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\UploadedFile;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class EngineProxyTest extends TestCase
{
    public function test_scientific_routes_are_forwarded_with_token_and_auth(): void
    {
        Http::fake(['engine.test/*' => Http::response(['ok' => true], 200)]);
        $h = $this->as('analyst');
        $this->postJson('/api/localization/scenario?x=1', ['kind' => 'jammer', 'seed' => 3], $h)->assertOk()->assertExactJson(['ok' => true]);
        Http::assertSent(fn ($r) => $r->url() === 'http://engine.test/api/localization/scenario?x=1' && $r->method() === 'POST'
            && $r->hasHeader('X-Gateway-Token', 'gw-test-token') && $r->hasHeader('Authorization', $h['Authorization'])
            && $r['kind'] === 'jammer' && $r->hasHeader('X-Gateway-Client-IP'));
    }

    public function test_unauthenticated_requests_never_reach_the_engine(): void
    {
        Http::fake();
        $this->getJson('/api/signal/series')->assertStatus(401);
        Http::assertNothingSent();
    }

    public function test_binary_responses_and_headers_pass_through(): void
    {
        Http::fake(['engine.test/*' => Http::response("PK\x03\x04zip", 200, ['Content-Type' => 'application/zip',
            'Content-Disposition' => 'attachment; filename="CG-2026-0001-evidence.zip"', 'X-Manifest-SHA256' => str_repeat('a', 64),
            'Set-Cookie' => 'leak=1'])]);
        $r = $this->get('/api/forensics/cases/1/export.zip', $this->as('investigator'))->assertOk();
        $this->assertSame("PK\x03\x04zip", $r->getContent());
        $r->assertHeader('X-Manifest-SHA256', str_repeat('a', 64))->assertHeader('Content-Type', 'application/zip')
            ->assertHeaderMissing('Set-Cookie');
    }

    public function test_multipart_upload_is_rebuilt_for_engine(): void
    {
        Http::fake(['engine.test/*' => Http::response(['imported' => 5], 200)]);
        $this->post('/api/network/import/opencellid', ['file' => UploadedFile::fake()->createWithContent('cells.csv', "radio,mcc\nLTE,001\n"),
            'note' => 'sample'], $this->as('admin'))->assertOk();
        Http::assertSent(fn ($r) => $r->isMultipart() && collect($r->data())->contains(fn ($p) => $p['name'] === 'file'
            && ($p['filename'] ?? '') === 'cells.csv'
            && str_contains(stream_get_contents($p['contents'], -1, 0), 'LTE,001')) && collect($r->data())->contains(fn ($p) => $p['name'] === 'note'));
    }

    public function test_engine_down_gives_502_and_errors_are_relayed(): void
    {
        Http::fake(['engine.test/api/rf/*' => fn () => throw new ConnectionException('refused'),
            'engine.test/api/crypto/*' => Http::response(['detail' => "Requires role 'analyst' or higher"], 403)]);
        $this->getJson('/api/rf/models', $this->as('viewer'))->assertStatus(502)->assertExactJson(['detail' => 'scientific engine unavailable']);
        $this->postJson('/api/crypto/x', [], $this->as('viewer'))->assertStatus(403);
    }

    public function test_health_reports_both_components(): void
    {
        Http::fake(['engine.test/api/health' => Http::response(['status' => 'ok', 'version' => '2.0.0', 'database' => true])]);
        $this->getJson('/api/health')->assertOk()->assertJsonPath('status', 'ok')->assertJsonPath('component', 'gateway')
            ->assertJsonPath('engine.reachable', true)->assertHeader('X-Content-Type-Options', 'nosniff');
        Http::fake(['engine.test/*' => fn () => throw new ConnectionException('down')]);
    }

    public function test_spa_fallback_and_api_404(): void
    {
        $dist = sys_get_temp_dir().'/cg-dist-'.bin2hex(random_bytes(3));
        mkdir("$dist/assets", 0777, true);
        file_put_contents("$dist/index.html", '<!doctype html><title>CELLGUARD</title>');
        file_put_contents("$dist/assets/app.js", 'console.log(1)');
        file_put_contents(sys_get_temp_dir().'/secret.txt', 'nope');
        config(['cellguard.frontend_dist' => $dist]);
        $this->get('/forensics')->assertOk()->assertSee('CELLGUARD', false);
        $js = $this->get('/assets/app.js')->assertOk()->assertHeader('Content-Type', 'text/javascript; charset=utf-8');
        $this->assertSame(realpath("$dist/assets/app.js"), $js->baseResponse->getFile()->getPathname());
        // traversal attempts fall back to index.html, never the file outside dist
        $this->get('/assets/..%2F..%2Fsecret.txt')->assertSee('<title>CELLGUARD</title>', false)->assertDontSee('nope');
        $this->get('/assets/../../secret.txt')->assertDontSee('nope');
        $this->getJson('/api')->assertStatus(404);
    }
}
