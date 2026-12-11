<?php

namespace Tests\Unit;

use App\Support\Canonical;
use App\Support\HashChain;
use App\Support\Jwt;
use App\Support\Time;
use Tests\TestCase;

/**
 * Vectors produced by the Python engine (backend/scripts/export_gateway_fixtures.py).
 * If any of these fail, chains written by one side would not verify on the other.
 */
class CrossLanguageVectorsTest extends TestCase
{
    private static function v(): object
    {
        return json_decode(file_get_contents(__DIR__.'/../fixtures/vectors.json'), false, 512, JSON_THROW_ON_ERROR);
    }

    public function test_canonical_json_matches_python_byte_for_byte(): void
    {
        foreach (self::v()->canonical as $i => $case) {
            $this->assertSame($case->canonical, Canonical::encode($case->value), "vector #$i");
        }
    }

    public function test_audit_chain_and_timestamp_format_match_python(): void
    {
        foreach (self::v()->audit_chain as $i => $a) {
            $this->assertSame($a->ts_iso, Time::iso($a->ts_sqlite), "iso #$i");
            $r = $a->record;
            $rec = HashChain::auditRecord($r->actor, $r->action, $r->object_type, $r->object_id, $r->outcome,
                $r->detail, $a->ts_sqlite);
            $this->assertSame($a->hash, HashChain::hash($a->previous, $rec), "audit #$i");
        }
    }

    public function test_custody_record_hash_matches_python(): void
    {
        $c = self::v()->custody;
        $r = $c->record;
        $rec = HashChain::custodyRecord($r->evidence_id, $r->actor, $r->action, $r->ts, $r->notes, $r->hash_at_event);
        $this->assertSame($c->hash, HashChain::hash($c->previous, $rec));
    }

    public function test_python_issued_jwt_is_accepted(): void
    {
        $j = self::v()->jwt;
        config(['cellguard.jwt_secret' => $j->secret]);
        $claims = Jwt::decode($j->token);
        $this->assertSame($j->sub, $claims['sub']);
        $this->assertSame($j->role, $claims['role']);
        config(['cellguard.jwt_secret' => 'a-different-secret-0123456789abcdef']);
        $this->expectException(\Throwable::class);
        Jwt::decode($j->token);
    }

    public function test_python_argon2id_hash_verifies_in_php(): void
    {
        $a = self::v()->argon2id;
        $this->assertTrue(password_verify($a->password, $a->hash));
        $this->assertFalse(password_verify('wrong', $a->hash));
        $this->assertFalse(password_needs_rehash($a->hash, PASSWORD_ARGON2ID, config('cellguard.argon2')));
    }

    public function test_python_float_repr(): void
    {
        foreach ([[0.1, '0.1'], [1e16, '1e+16'], [1e15, '1000000000000000.0'], [1.5e-7, '1.5e-07'], [-0.0, '-0.0'],
            [0.0001, '0.0001'], [1 / 3, '0.3333333333333333']] as [$f, $want]) {
            $this->assertSame($want, Canonical::pyFloat($f));
        }
    }
}
