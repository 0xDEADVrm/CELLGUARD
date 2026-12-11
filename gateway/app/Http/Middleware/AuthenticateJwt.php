<?php

namespace App\Http\Middleware;

use App\Support\Jwt;
use App\Support\Time;
use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Symfony\Component\HttpFoundation\Response;
use Throwable;

/** Bearer-token authentication. Sets the request attribute "cg_user" (app_user row). */
class AuthenticateJwt
{
    public function handle(Request $request, Closure $next): Response
    {
        $token = $request->bearerToken();
        if (! $token) {
            return response()->json(['detail' => 'Not authenticated'], 401, ['WWW-Authenticate' => 'Bearer']);
        }
        try {
            $claims = Jwt::decode($token);
        } catch (Throwable) {
            return response()->json(['detail' => 'Invalid or expired token'], 401, ['WWW-Authenticate' => 'Bearer']);
        }
        $user = DB::table('app_user')->where('username', $claims['sub'])->first();
        if (! $user || ! $user->is_active) {
            return response()->json(['detail' => 'User inactive'], 401);
        }
        // Sign-out ends every token issued before it (tokens are otherwise stateless until expiry).
        $out = DB::table('user_presence')->where('username', $user->username)->value('last_logout_utc');
        if ($out && self::issuedBefore($claims, Time::parse($out))) {
            return response()->json(['detail' => 'Signed out; sign in again'], 401, ['WWW-Authenticate' => 'Bearer']);
        }
        $request->attributes->set('cg_user', $user);

        return $next($request);
    }

    /** True when the token was issued at or before the sign-out instant. */
    private static function issuedBefore(array $claims, \DateTimeImmutable $logout): bool
    {
        $outMs = (int) floor((float) $logout->format('U.u') * 1000);
        if (isset($claims['iat_ms'])) {
            return (int) $claims['iat_ms'] <= $outMs;
        }

        return (int) $claims['iat'] <= intdiv($outMs, 1000); // tokens issued by the engine (legacy login path)
    }
}
