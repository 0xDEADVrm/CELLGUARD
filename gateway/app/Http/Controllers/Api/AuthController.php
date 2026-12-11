<?php

namespace App\Http\Controllers\Api;

use App\Services\EngineClient;
use App\Support\HashChain;
use App\Support\Jwt;
use App\Support\Time;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\RateLimiter;

/**
 * POST /api/auth/login, POST /api/auth/logout, GET /api/auth/me.
 * Argon2id (PHC) password verification shared with the engine; lockout after 5 failures for
 * 15 minutes; per-IP rate limit; every attempt is written to the hash-chained audit log.
 */
class AuthController extends ApiController
{
    /** Verified against when the username does not exist, to equalise response timing. */
    private const DUMMY_HASH = '$argon2id$v=19$m=65536,t=4,p=1$Z29Fbk9pVGdqdy9jbHNTUg$/yobc1v1HoDYROeva4PmwfEv/9B8a1pagTu3jsqBdzU';

    public function login(Request $request, EngineClient $engine)
    {
        $ip = $request->ip() ?? 'unknown';
        $key = 'login:'.$ip;
        if (RateLimiter::tooManyAttempts($key, (int) config('cellguard.login_rate_limit_per_minute'))) {
            $this->abort(429, 'Too many attempts; slow down');
        }
        RateLimiter::hit($key, 60);

        $body = $request->validate([
            'username' => 'required|string|max:64',
            'password' => 'required|string|max:256',
        ]);
        $u = DB::table('app_user')->where('username', $body['username'])->first();
        $now = Time::now();
        // A fresh install whose setup never finished has no accounts at all: say how to fix it instead of
        // "Invalid credentials". This reveals only that the installation is empty.
        if (! $u && ! DB::table('app_user')->exists()) {
            $this->abort(409, 'No administrator account exists yet. In the backend folder run: '
                .'python -m app.setup --admin admin (password: at least 12 characters), then sign in.');
        }

        if ($u && $u->locked_until && Time::parse($u->locked_until) > $now) {
            HashChain::audit($body['username'], 'login', 'user', null, 'denied', ['reason' => 'locked']);
            $this->abort(423, 'Account temporarily locked');
        }
        // Accounts still carrying a v1.0 scrypt hash: let the engine verify and upgrade it to Argon2id.
        if ($u && ! str_starts_with($u->password_hash, '$argon2id$')) {
            return $engine->forward($request, 'api/auth/login');
        }

        $ok = $u ? password_verify($body['password'], $u->password_hash) : password_verify($body['password'], self::DUMMY_HASH);
        if (! $u || ! $u->is_active || ! $ok) {
            if ($u) {
                $failed = (int) $u->failed_logins + 1;
                $upd = ['failed_logins' => $failed];
                if ($failed >= config('cellguard.lock_after')) {
                    $upd = ['failed_logins' => 0,
                        'locked_until' => Time::db($now->modify('+'.config('cellguard.lock_minutes').' minutes'))];
                }
                DB::table('app_user')->where('id', $u->id)->update($upd);
            }
            HashChain::audit($body['username'], 'login', 'user', null, 'failure', ['ip' => $ip]);
            $this->abort(401, 'Invalid credentials');
        }

        $upd = ['failed_logins' => 0, 'locked_until' => null];
        if (password_needs_rehash($u->password_hash, PASSWORD_ARGON2ID, config('cellguard.argon2'))) {
            $upd['password_hash'] = password_hash($body['password'], PASSWORD_ARGON2ID, config('cellguard.argon2'));
        }
        DB::table('app_user')->where('id', $u->id)->update($upd);
        HashChain::audit($u->username, 'login', 'user', $u->id, 'success', ['ip' => $ip]);

        return ['access_token' => Jwt::issue($u->username, $u->role), 'token_type' => 'bearer',
            'user' => ['username' => $u->username, 'role' => $u->role]];
    }

    /** Ends the session: tokens issued before now stop working (AuthenticateJwt); RecordActivity logs it. */
    public function logout(Request $request)
    {
        $u = $this->user($request);
        HashChain::audit($u->username, 'logout', 'user', $u->id, 'success', ['ip' => $request->ip() ?? 'unknown']);

        return ['ok' => true];
    }

    public function me(Request $request)
    {
        $u = $this->user($request);

        return ['username' => $u->username, 'role' => $u->role];
    }
}
