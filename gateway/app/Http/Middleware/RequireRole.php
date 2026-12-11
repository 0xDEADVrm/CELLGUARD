<?php

namespace App\Http\Middleware;

use App\Support\Roles;
use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

/** Usage: ->middleware('role:investigator'). Must run after AuthenticateJwt. */
class RequireRole
{
    public function handle(Request $request, Closure $next, string $min): Response
    {
        $user = $request->attributes->get('cg_user');
        if (! Roles::atLeast($user?->role, $min)) {
            return response()->json(['detail' => "Requires role '$min' or higher"], 403);
        }

        return $next($request);
    }
}
