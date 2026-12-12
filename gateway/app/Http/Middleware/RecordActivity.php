<?php

namespace App\Http\Middleware;

use App\Support\ActivityLog;
use App\Support\Jwt;
use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Log;
use Symfony\Component\HttpFoundation\BinaryFileResponse;
use Symfony\Component\HttpFoundation\Response;
use Symfony\Component\HttpFoundation\StreamedResponse;
use Throwable;

/**
 * Records what every signed-in user does through the API so administrators can review it
 * (Settings & Admin → User Activity). Categories:
 *
 *   page      SPA page opened (beacon POST /api/activity/view)
 *   view      data read (GET)
 *   analyze   analysis/simulation run (POST to an analysis module)
 *   download  any response sent as a file (Content-Disposition): filename, size, SHA-256
 *   upload    request carrying files: names, sizes, SHA-256
 *   modify    create/update in workflow modules (alerts, forensics, admin, live devices, imports)
 *   login / logout / denied (401/403/423)
 *
 * Skipped: requests marked X-CG-Poll: 1 (dashboard auto-refresh), /api/health, device ingestion
 * (authenticated by device token, counted on the device instead). Secrets are redacted
 * (ActivityLog::redact). A logging failure never fails the user's request.
 */
class RecordActivity
{
    private const ANALYSIS = ['signal', 'spectrum', 'rf', 'crypto', 'security', 'anomaly', 'localization', 'lab', 'reports', 'field'];

    public function handle(Request $request, Closure $next): Response
    {
        $t0 = hrtime(true);
        $response = $next($request);
        try {
            $this->log($request, $response, (hrtime(true) - $t0) / 1e6);
        } catch (Throwable $e) {
            Log::warning('activity log failed: '.$e->getMessage());
        }

        return $response;
    }

    private function log(Request $request, Response $response, float $ms): void
    {
        $path = '/'.ltrim($request->path(), '/');
        if ($path === '/api/health' || str_starts_with($path, '/api/live/ingest/') || ! str_starts_with($path, '/api/')) {
            return;
        }
        $status = $response->getStatusCode();
        $user = $request->attributes->get('cg_user');
        $isLogin = $path === '/api/auth/login';
        if ($request->headers->get('X-CG-Poll') === '1' && $status < 400) {
            if ($user) {
                ActivityLog::touchPresence($user->username, $user->role, $request->ip());
            }

            return;
        }
        $username = $user->username ?? ($isLogin ? (string) mb_substr((string) $request->input('username', ''), 0, 64) : null);
        $role = $user->role ?? null;
        if ($username === null || $username === '') {
            $username = $this->tokenSubject($request) ?? '(anonymous)';
        }

        $seg = explode('/', trim(substr($path, 5), '/'));
        $prefix = $seg[0] ?? '';
        $module = ActivityLog::MODULES[$prefix] ?? ucfirst($prefix ?: 'api');
        $method = strtoupper($request->method());
        $template = preg_replace('#/\d+(?=/|$)#', '/{id}', $path);
        $e = ['username' => $username, 'role' => $role, 'module' => $module, 'method' => $method, 'path' => $path,
            'status' => $status, 'duration_ms' => round($ms, 1), 'ip' => $request->ip(),
            'user_agent' => $request->userAgent(), 'action' => "$method $template"];
        $detail = [];
        $ids = [];
        preg_match_all('#/(\d+)(?=/|$)#', $path, $m);
        if ($m[1]) {
            $ids = array_map('intval', $m[1]);
            $detail['ids'] = $ids;
        }
        if ($q = $request->query()) {
            $detail['query'] = ActivityLog::redact($q);
        }

        if ($isLogin) {
            $e['category'] = $status === 200 ? 'login' : 'denied';
            $e['action'] = $status === 200 ? 'Signed in' : "Sign-in failed ($status)";
            if ($status === 200) {
                $role = $e['role'] = DB::table('app_user')->where('username', $username)->value('role');
            }
        } elseif ($path === '/api/auth/logout') {
            $e['category'] = 'logout';
            $e['action'] = 'Signed out';
        } elseif ($path === '/api/activity/view') {
            $page = (string) $request->input('page', '');
            $e['category'] = 'page';
            $e['path'] = mb_substr($page, 0, 255);
            $base = '/'.(explode('/', trim($page, '/'))[0] ?? '');
            $e['module'] = ActivityLog::PAGES[$base] ?? 'Page';
            $e['action'] = 'Opened '.$e['module'];
            if (preg_match('#^/[a-z]+/(\d+)#', $page, $pm)) {
                $detail['ids'] = [(int) $pm[1]];
            }
        } elseif (in_array($status, [401, 403, 423], true)) {
            $e['category'] = 'denied';
        } else {
            $disp = (string) $response->headers->get('Content-Disposition', '');
            if ($disp !== '' && $method === 'GET' && $status < 400) {
                $e['category'] = 'download';
                [$e['filename'], $e['bytes'], $e['content_sha256']] = $this->fileInfo($response, $disp);
                $e['action'] = 'Downloaded '.($e['filename'] ?? 'file');
            } elseif ($request->allFiles()) {
                $e['category'] = 'upload';
                $files = [];
                foreach ($request->allFiles() as $field => $f) {
                    foreach (is_array($f) ? $f : [$f] as $file) {
                        $files[] = ['field' => $field, 'name' => mb_substr($file->getClientOriginalName(), 0, 120),
                            'bytes' => $file->getSize(), 'sha256' => hash_file('sha256', $file->getRealPath())];
                    }
                }
                $detail['files'] = $files;
                $e['filename'] = $files[0]['name'] ?? null;
                $e['content_sha256'] = $files[0]['sha256'] ?? null;
                $e['bytes'] = array_sum(array_column($files, 'bytes'));
                $detail['fields'] = ActivityLog::redact($request->except(array_keys($request->allFiles())));
            } elseif (in_array($method, ['GET', 'HEAD'], true)) {
                $e['category'] = 'view';
            } else {
                $isAnalysis = in_array($prefix, self::ANALYSIS, true);
                $e['category'] = $isAnalysis ? 'analyze' : 'modify';
                $body = $request->isJson() ? $request->json()->all() : $request->post();
                if ($body) {
                    $detail['params'] = ActivityLog::redact($body);
                }
            }
            if ($status >= 400) {
                $detail['error'] = true;
            }
        }
        $e['detail'] = $detail ?: new \stdClass;
        $e['role'] = $role;
        ActivityLog::append($e);
        if ($e['category'] !== 'denied' || $isLogin) {
            ActivityLog::touchPresence($username, $role, $request->ip(),
                $e['category'] === 'page' ? $e['path'] : null, in_array($e['category'], ['login', 'logout'], true) ? $e['category'] : null);
        }
    }

    /** @return array{0: ?string, 1: ?int, 2: ?string} */
    private function fileInfo(Response $r, string $disp): array
    {
        $name = null;
        if (preg_match("/filename\\*=UTF-8''([^;]+)/i", $disp, $m)) {
            $name = rawurldecode($m[1]);
        } elseif (preg_match('/filename="?([^";]+)"?/i', $disp, $m)) {
            $name = $m[1];
        }
        if ($r instanceof BinaryFileResponse) {
            $p = $r->getFile()->getPathname();

            return [$name, filesize($p) ?: null, hash_file('sha256', $p)];
        }
        if ($r instanceof StreamedResponse) {
            return [$name, null, null];
        }
        $c = (string) $r->getContent();

        return [$name, strlen($c), hash('sha256', $c)];
    }

    private function tokenSubject(Request $request): ?string
    {
        $t = $request->bearerToken();
        if (! $t) {
            return null;
        }
        try {
            return mb_substr((string) (Jwt::decode($t)['sub'] ?? ''), 0, 64) ?: null;
        } catch (Throwable) {
            return null;
        }
    }
}
