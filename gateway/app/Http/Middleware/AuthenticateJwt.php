<?php

namespace App\Http\Middleware;

use App\Support\Jwt;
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
        $request->attributes->set('cg_user', $user);

        return $next($request);
    }
}
