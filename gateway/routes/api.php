<?php

use App\Http\Controllers\Api\ActivityController;
use App\Http\Controllers\Api\AdminController;
use App\Http\Controllers\Api\AlertController;
use App\Http\Controllers\Api\AuthController;
use App\Http\Controllers\Api\EngineProxyController;
use App\Http\Controllers\Api\ForensicsController;
use App\Services\EngineClient;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\RateLimiter;
use Illuminate\Support\Facades\Route;

/*
| CELLGUARD public API (prefix /api).
|
| Native (Laravel): identity, RBAC, users, audit log, alert workflow, forensic cases/evidence/custody.
| Forwarded (Python engine): network map, signal, spectrum, RF, crypto, security monitor, anomaly
| detection, source localization, attack/defense lab, reports & validation, settings, overview,
| case PDF reports and signed export bundles.
*/

Route::get('health', [AdminController::class, 'health']);
Route::post('auth/login', [AuthController::class, 'login']);
// Live sensors authenticate with their own device token (X-Device-Token); the engine verifies it.
// v2.4: rate-limited per device token (CELLGUARD_INGEST_RATE_LIMIT_PER_MINUTE); agents back off on 429 and keep
// their queue, so throttling delays data but never loses it.
Route::post('live/ingest/{kind}', function (Request $r, EngineClient $engine, string $kind) {
    $tok = (string) $r->header('X-Device-Token', '');
    $key = 'ingest:'.hash('sha256', $tok !== '' ? $tok : 'ip:'.$r->ip());
    $limit = (int) config('cellguard.ingest_rate_limit_per_minute');
    if (RateLimiter::tooManyAttempts($key, $limit)) {
        return response()->json(['detail' => 'too many requests from this sensor; retry later (queued data is kept)'], 429)
            ->header('Retry-After', (string) RateLimiter::availableIn($key));
    }
    RateLimiter::hit($key, 60);

    return $engine->forward($r, 'api/live/ingest/'.$kind);
})->where('kind', 'cells|sweeps|heartbeat');

if (config('cellguard.env') !== 'prod') {
    // Engine OpenAPI explorer (disabled in production on both sides).
    foreach (['docs', 'openapi.json', 'docs/oauth2-redirect'] as $p) {
        Route::get($p, EngineProxyController::class)->defaults('path', $p);
    }
}

Route::middleware('jwt')->group(function () {
    Route::get('auth/me', [AuthController::class, 'me']);
    Route::post('auth/logout', [AuthController::class, 'logout']);
    Route::post('activity/view', [ActivityController::class, 'pageView']);
    Route::get('gateway', fn () => [
        'component' => 'gateway', 'version' => config('cellguard.version'), 'framework' => 'Laravel '.app()->version(),
        'native' => ['auth (login, logout)', 'admin/users', 'admin/audit', 'admin/activity (user activity monitoring)', 'alerts', 'forensics (cases, notes, evidence, custody)'],
        'engine' => ['url_configured' => (bool) config('cellguard.engine_url'), 'gateway_token' => (bool) config('cellguard.gateway_token')],
    ]);

    Route::middleware('role:viewer')->group(function () {
        Route::get('alerts', [AlertController::class, 'index']);
        Route::get('alerts/stats', [AlertController::class, 'stats']);
        Route::get('alerts/{id}', [AlertController::class, 'show'])->whereNumber('id');

        Route::get('forensics/cases', [ForensicsController::class, 'indexCases']);
        Route::get('forensics/cases/{id}', [ForensicsController::class, 'showCase'])->whereNumber('id');
        Route::get('forensics/evidence/{id}/custody', [ForensicsController::class, 'custody'])->whereNumber('id');
    });
    Route::patch('alerts/{id}', [AlertController::class, 'update'])->whereNumber('id')->middleware('role:analyst');

    Route::middleware('role:investigator')->prefix('forensics')->group(function () {
        Route::post('cases', [ForensicsController::class, 'storeCase']);
        Route::patch('cases/{id}', [ForensicsController::class, 'updateCase'])->whereNumber('id');
        Route::post('cases/{id}/notes', [ForensicsController::class, 'addNote'])->whereNumber('id');
        Route::post('cases/{id}/evidence', [ForensicsController::class, 'uploadEvidence'])->whereNumber('id');
        Route::post('cases/{id}/evidence/from-alert/{alertId}', [ForensicsController::class, 'evidenceFromAlert'])
            ->whereNumber(['id', 'alertId']);
        Route::post('evidence/{id}/verify', [ForensicsController::class, 'verify'])->whereNumber('id');
    });

    Route::middleware('role:admin')->prefix('admin')->group(function () {
        Route::get('users', [AdminController::class, 'users']);
        Route::post('users', [AdminController::class, 'createUser']);
        Route::patch('users/{id}', [AdminController::class, 'updateUser'])->whereNumber('id');
        Route::get('audit', [AdminController::class, 'audit']);
        Route::get('activity', [ActivityController::class, 'index']);
        Route::get('activity/summary', [ActivityController::class, 'summary']);
        Route::get('activity/verify', [ActivityController::class, 'verify']);
        Route::get('activity/export.csv', [ActivityController::class, 'export']);
    });

    // Everything else → Python engine (it re-validates the JWT and enforces RBAC per endpoint).
    Route::any('{path}', EngineProxyController::class)->where('path', '.*');
});

Route::any('{path?}', fn () => response()->json(['detail' => 'Not Found'], 404))->where('path', '.*');
