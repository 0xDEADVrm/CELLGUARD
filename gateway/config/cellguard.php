<?php

/*
| CELLGUARD gateway configuration.
|
| The Laravel gateway is the public entry point. It owns identity, RBAC, the alert
| workflow, forensic case management and the audit trail, and forwards scientific
| work (signal, spectrum, RF, crypto, ML, localization, lab, reports) to the
| private Python engine. Secrets come from the environment; in local/dev mode the
| JWT secret is read from the file the engine creates (backend/data/keys/jwt_secret),
| so both processes sign/verify the same HS256 tokens without copying secrets around.
*/

$keysDir = env('CELLGUARD_KEYS_DIR', dirname(base_path()).'/backend/data/keys');

return [
    'version' => '2.4.0',
    'env' => env('CELLGUARD_ENV', 'dev'),

    'engine_url' => rtrim(env('CELLGUARD_ENGINE_URL', 'http://127.0.0.1:8000'), '/'),
    'engine_timeout' => (int) env('CELLGUARD_ENGINE_TIMEOUT', 180),
    'gateway_token' => env('CELLGUARD_GATEWAY_TOKEN', ''),

    'keys_dir' => $keysDir,
    'jwt_secret' => env('CELLGUARD_JWT_SECRET', ''),
    'jwt_ttl_minutes' => (int) env('CELLGUARD_ACCESS_TOKEN_MINUTES', 60),

    'evidence_dir' => env('CELLGUARD_EVIDENCE_DIR', dirname(base_path()).'/backend/data/evidence'),
    'max_upload_mb' => (int) env('CELLGUARD_MAX_UPLOAD_MB', 50),
    'ingest_rate_limit_per_minute' => (int) env('CELLGUARD_INGEST_RATE_LIMIT_PER_MINUTE', 120),
    'login_rate_limit_per_minute' => (int) env('CELLGUARD_LOGIN_RATE_LIMIT_PER_MINUTE', 10),
    'lock_after' => 5,
    'lock_minutes' => 15,

    // React production build served by the gateway (nginx serves it directly in Docker).
    'frontend_dist' => env('CELLGUARD_FRONTEND_DIST', dirname(base_path()).'/frontend/dist'),

    // Must match the engine's Argon2id parameters (backend/app/core/security.py).
    'argon2' => ['memory_cost' => 65536, 'time_cost' => 4, 'threads' => 1],
];
