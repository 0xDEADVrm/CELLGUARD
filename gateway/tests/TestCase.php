<?php

namespace Tests;

use App\Support\Jwt;
use App\Support\Time;
use Illuminate\Foundation\Testing\TestCase as BaseTestCase;
use Illuminate\Support\Facades\DB;

abstract class TestCase extends BaseTestCase
{
    protected string $evidenceDir;

    public const PASSWORD = 'Test-Password-2026!';

    /** Argon2id hash computed once per process (64 MiB / t=4 is deliberately slow). */
    private static ?string $hash = null;

    protected function setUp(): void
    {
        parent::setUp();
        // The engine owns the schema; load exactly what SQLAlchemy creates (scripts/export_gateway_fixtures.py).
        DB::unprepared(file_get_contents(__DIR__.'/fixtures/schema.sqlite.sql'));
        $this->evidenceDir = sys_get_temp_dir().'/cg-gw-test-'.bin2hex(random_bytes(4));
        config([
            'cellguard.jwt_secret' => 'gateway-test-secret-0123456789abcdef0123',
            'cellguard.evidence_dir' => $this->evidenceDir,
            'cellguard.engine_url' => 'http://engine.test',
            'cellguard.gateway_token' => 'gw-test-token',
            'cellguard.env' => 'test',
        ]);
        self::$hash ??= password_hash(self::PASSWORD, PASSWORD_ARGON2ID, config('cellguard.argon2'));
        foreach (['viewer', 'analyst', 'investigator', 'admin'] as $role) {
            DB::table('app_user')->insert(['username' => $role, 'password_hash' => self::$hash, 'role' => $role,
                'is_active' => true, 'failed_logins' => 0, 'created_at' => Time::db(Time::now())]);
        }
    }

    protected function tearDown(): void
    {
        if (is_dir($this->evidenceDir)) {
            exec('chmod -R u+w '.escapeshellarg($this->evidenceDir).' && rm -rf '.escapeshellarg($this->evidenceDir));
        }
        parent::tearDown();
    }

    protected function as(string $role): array
    {
        return ['Authorization' => 'Bearer '.Jwt::issue($role, $role), 'Accept' => 'application/json'];
    }
}
