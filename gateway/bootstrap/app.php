<?php

use App\Http\Middleware\AuthenticateJwt;
use App\Http\Middleware\RecordActivity;
use App\Http\Middleware\RequireRole;
use App\Http\Middleware\SecurityHeaders;
use Illuminate\Foundation\Application;
use Illuminate\Foundation\Configuration\Exceptions;
use Illuminate\Foundation\Configuration\Middleware;
use Illuminate\Http\Request;
use Illuminate\Routing\Middleware\ThrottleRequests;
use Illuminate\Support\Facades\Route;
use Illuminate\Validation\ValidationException;
use Symfony\Component\HttpKernel\Exception\HttpExceptionInterface;

return Application::configure(basePath: dirname(__DIR__))
    ->withRouting(
        commands: __DIR__.'/../routes/console.php',
        using: function () {
            // No session/cookie/CSRF middleware: the API is stateless bearer-token auth and the SPA is static.
            Route::prefix('api')->middleware('api')->group(base_path('routes/api.php'));
            Route::group([], base_path('routes/web.php'));
        },
    )
    ->withMiddleware(function (Middleware $middleware): void {
        $middleware->prepend(SecurityHeaders::class);
        $middleware->alias(['jwt' => AuthenticateJwt::class, 'role' => RequireRole::class]);
        // Behind nginx (Docker): trust the proxy addresses given in TRUSTED_PROXIES for client IPs.
        $tp = (string) env('TRUSTED_PROXIES', '');
        $middleware->trustProxies(at: $tp === '*' ? '*' : (array_filter(explode(',', $tp)) ?: null));
        $middleware->api(remove: [ThrottleRequests::class.':api'], append: [RecordActivity::class]);
    })
    ->withExceptions(function (Exceptions $exceptions): void {
        $exceptions->dontReportDuplicates();
        // FastAPI-compatible error bodies ({"detail": ...}) so the React client handles both identically.
        $exceptions->render(function (Throwable $e, Request $request) {
            if (! $request->is('api/*') && ! $request->expectsJson()) {
                return null;
            }
            if ($e instanceof ValidationException) {
                $msgs = collect($e->errors())->map(fn ($m, $f) => "$f: ".implode(' ', $m))->values()->all();

                return response()->json(['detail' => implode('; ', $msgs)], 422);
            }
            if ($e instanceof HttpExceptionInterface) {
                return response()->json(['detail' => $e->getMessage() ?: 'error'], $e->getStatusCode(), $e->getHeaders());
            }
            report($e);

            return response()->json(['detail' => 'internal error'], 500);
        });
    })->create();
