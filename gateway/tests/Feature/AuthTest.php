<?php

namespace Tests\Feature;

use App\Support\HashChain;
use App\Support\Jwt;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class AuthTest extends TestCase
{
    public function test_login_issues_engine_compatible_token_and_audits(): void
    {
        $r = $this->postJson('/api/auth/login', ['username' => 'analyst', 'password' => self::PASSWORD])->assertOk();
        $claims = Jwt::decode($r->json('access_token'));
        $this->assertSame(['analyst', 'analyst', 'cellguard'], [$claims['sub'], $claims['role'], $claims['iss']]);
        $this->assertSame(3600, $claims['exp'] - $claims['iat']);
        $this->getJson('/api/auth/me', ['Authorization' => 'Bearer '.$r->json('access_token')])
            ->assertOk()->assertExactJson(['username' => 'analyst', 'role' => 'analyst']);
        $ev = DB::table('audit_event')->orderByDesc('id')->first();
        $this->assertSame(['analyst', 'login', 'success'], [$ev->actor, $ev->action, $ev->outcome]);
        $this->assertTrue(HashChain::verifyAudit()['valid']);
    }

    public function test_bad_password_unknown_user_and_lockout(): void
    {
        $this->postJson('/api/auth/login', ['username' => 'ghost', 'password' => 'x'])->assertStatus(401)
            ->assertExactJson(['detail' => 'Invalid credentials']);
        for ($i = 0; $i < 5; $i++) {
            $this->postJson('/api/auth/login', ['username' => 'viewer', 'password' => 'wrong'])->assertStatus(401);
        }
        $this->assertNotNull(DB::table('app_user')->where('username', 'viewer')->value('locked_until'));
        // Correct password is refused while locked
        $this->postJson('/api/auth/login', ['username' => 'viewer', 'password' => self::PASSWORD])->assertStatus(423);
        $this->assertSame('denied', DB::table('audit_event')->orderByDesc('id')->value('outcome'));
        $this->assertTrue(HashChain::verifyAudit()['valid']);
    }

    public function test_empty_install_explains_how_to_create_the_admin(): void
    {
        DB::table('app_user')->delete();
        $r = $this->postJson('/api/auth/login', ['username' => 'admin', 'password' => 'whatever-pass-1'])->assertStatus(409);
        $this->assertStringContainsString('python -m app.setup --admin admin', $r->json('detail'));
        $this->assertStringContainsString('at least 12 characters', $r->json('detail'));
    }

    public function test_rate_limit(): void
    {
        config(['cellguard.login_rate_limit_per_minute' => 3]);
        for ($i = 0; $i < 3; $i++) {
            $this->postJson('/api/auth/login', ['username' => 'nobody', 'password' => 'x'])->assertStatus(401);
        }
        $this->postJson('/api/auth/login', ['username' => 'nobody', 'password' => 'x'])->assertStatus(429);
    }

    public function test_token_validation(): void
    {
        $this->getJson('/api/auth/me')->assertStatus(401)->assertHeader('WWW-Authenticate', 'Bearer');
        $this->getJson('/api/auth/me', ['Authorization' => 'Bearer not.a.jwt'])->assertStatus(401);
        $forged = \Firebase\JWT\JWT::encode(['sub' => 'admin', 'role' => 'admin', 'iat' => time(), 'exp' => time() + 60,
            'iss' => 'cellguard'], 'attacker-chosen-secret-0123456789abcdef', 'HS256');
        $this->getJson('/api/auth/me', ['Authorization' => "Bearer $forged"])->assertStatus(401);
        $expired = \Firebase\JWT\JWT::encode(['sub' => 'admin', 'role' => 'admin', 'iat' => time() - 7200, 'exp' => time() - 3600,
            'iss' => 'cellguard'], config('cellguard.jwt_secret'), 'HS256');
        $this->getJson('/api/auth/me', ['Authorization' => "Bearer $expired"])->assertStatus(401);
        $wrongIss = \Firebase\JWT\JWT::encode(['sub' => 'admin', 'role' => 'admin', 'iat' => time(), 'exp' => time() + 60,
            'iss' => 'other'], config('cellguard.jwt_secret'), 'HS256');
        $this->getJson('/api/auth/me', ['Authorization' => "Bearer $wrongIss"])->assertStatus(401);
        DB::table('app_user')->where('username', 'analyst')->update(['is_active' => false]);
        $this->getJson('/api/auth/me', $this->as('analyst'))->assertStatus(401);
    }

    public function test_legacy_scrypt_account_is_verified_and_upgraded_by_engine(): void
    {
        DB::table('app_user')->where('username', 'viewer')->update(['password_hash' => 'scrypt$32768$8$1$c2FsdA==$a2V5']);
        Http::fake(['engine.test/api/auth/login' => Http::response(['access_token' => 'x', 'token_type' => 'bearer'], 200)]);
        $this->postJson('/api/auth/login', ['username' => 'viewer', 'password' => 'whatever'])->assertOk();
        Http::assertSent(fn ($req) => $req->url() === 'http://engine.test/api/auth/login'
            && $req->hasHeader('X-Gateway-Token', 'gw-test-token') && $req['username'] === 'viewer');
    }
}
