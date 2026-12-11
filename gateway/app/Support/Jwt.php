<?php

namespace App\Support;

use Firebase\JWT\JWT as FJwt;
use Firebase\JWT\Key;
use RuntimeException;

/**
 * HS256 access tokens with the same claims as the engine (sub, role, iat, exp, iss="cellguard"),
 * so a token issued by the gateway is accepted by the engine and vice versa.
 */
final class Jwt
{
    public const ISSUER = 'cellguard';

    public static function secret(): string
    {
        $s = (string) config('cellguard.jwt_secret');
        if ($s !== '') {
            if (config('cellguard.env') === 'prod' && strlen($s) < 32) {
                throw new RuntimeException('CELLGUARD_JWT_SECRET must be at least 32 characters in production');
            }

            return $s;
        }
        if (config('cellguard.env') === 'prod') {
            throw new RuntimeException('CELLGUARD_JWT_SECRET must be set in production');
        }

        return self::devSharedSecret(config('cellguard.keys_dir').'/jwt_secret');
    }

    /** Same file and format as the engine's config._dev_shared_secret (created 0600, exclusive). */
    private static function devSharedSecret(string $path): string
    {
        if (is_file($path)) {
            return trim((string) file_get_contents($path));
        }
        if (! is_dir(dirname($path))) {
            mkdir(dirname($path), 0700, true);
        }
        $old = umask(0077);
        $fh = @fopen($path, 'x');
        umask($old);
        if ($fh === false) { // created concurrently by the engine
            return trim((string) file_get_contents($path));
        }
        $token = rtrim(strtr(base64_encode(random_bytes(48)), '+/', '-_'), '=');
        fwrite($fh, $token);
        fclose($fh);
        chmod($path, 0600);

        return $token;
    }

    public static function issue(string $username, string $role): string
    {
        $now = time();

        // iat_ms: millisecond issue time, so a sign-out revokes tokens issued earlier in the same second.
        return FJwt::encode(['sub' => $username, 'role' => $role, 'iat' => $now, 'iat_ms' => (int) floor(microtime(true) * 1000),
            'exp' => $now + 60 * (int) config('cellguard.jwt_ttl_minutes'), 'iss' => self::ISSUER], self::secret(), 'HS256');
    }

    /** @return array{sub:string, role:string, iat:int, exp:int} */
    public static function decode(string $token): array
    {
        FJwt::$leeway = 0;
        $p = (array) FJwt::decode($token, new Key(self::secret(), 'HS256')); // checks signature, exp, iat, nbf
        foreach (['sub', 'exp', 'iat'] as $claim) {
            if (! isset($p[$claim])) {
                throw new RuntimeException("missing claim $claim");
            }
        }
        if (($p['iss'] ?? null) !== self::ISSUER) {
            throw new RuntimeException('bad issuer');
        }

        return $p;
    }
}
