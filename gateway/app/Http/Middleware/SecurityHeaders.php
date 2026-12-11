<?php

namespace App\Http\Middleware;

use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Log;
use Symfony\Component\HttpFoundation\Response;

/** Request id, request-size guard, security headers and one structured access-log line. */
class SecurityHeaders
{
    public function handle(Request $request, Closure $next): Response
    {
        $rid = $request->headers->get('X-Request-ID');
        if (! $rid || ! preg_match('/^[A-Za-z0-9._-]{1,64}$/', $rid)) {
            $rid = bin2hex(random_bytes(8));
            $request->headers->set('X-Request-ID', $rid);
        }
        $max = (int) config('cellguard.max_upload_mb') * 1048576 + 4096;
        if ((int) $request->headers->get('Content-Length', '0') > $max) {
            return response()->json(['detail' => 'request too large'], 413);
        }
        $t0 = hrtime(true);
        $resp = $next($request);
        $h = $resp->headers;
        $h->set('X-Request-ID', $rid);
        $h->set('X-Content-Type-Options', 'nosniff');
        $h->set('X-Frame-Options', 'DENY');
        $h->set('Referrer-Policy', 'no-referrer');
        if ($request->is('api/*')) {
            $h->set('Cache-Control', 'no-store');
        }
        if (config('cellguard.env') === 'prod') {
            $h->set('Strict-Transport-Security', 'max-age=31536000; includeSubDomains');
        }
        Log::info('request', ['rid' => $rid, 'method' => $request->method(), 'path' => '/'.$request->path(),
            'status' => $resp->getStatusCode(), 'ms' => round((hrtime(true) - $t0) / 1e6, 1)]);

        return $resp;
    }
}
