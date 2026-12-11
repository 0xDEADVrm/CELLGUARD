<?php

namespace App\Http\Controllers\Api;

use App\Support\ActivityLog;
use App\Support\Canonical;
use App\Support\Time;
use Illuminate\Database\Query\Builder;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

/**
 * User-activity review for administrators: who opened which page, what they analysed, which
 * reports/files they downloaded or uploaded, what they changed, sign-ins and denied requests.
 * Every user (including other admins) is visible here; the log is hash-chained (verify()).
 */
class ActivityController extends ApiController
{
    private const ONLINE_SECONDS = 120;

    /** POST /api/activity/view {page, title?}: SPA page-view beacon (recorded by RecordActivity). */
    public function pageView(Request $request)
    {
        $request->validate(['page' => ['required', 'string', 'max:255', 'regex:#^/[A-Za-z0-9/_\-.]*$#'],
            'title' => 'nullable|string|max:128']);

        return ['ok' => true];
    }

    private function filtered(Request $request): Builder
    {
        $v = $request->validate([
            'username' => 'nullable|string|max:64', 'role' => 'nullable|in:viewer,analyst,investigator,admin',
            'category' => 'nullable|string|max:128', 'module' => 'nullable|string|max:64', 'q' => 'nullable|string|max:128',
            'since' => 'nullable|date', 'until' => 'nullable|date',
        ]);
        $q = DB::table('activity_event');
        foreach (['username', 'role', 'module'] as $k) {
            if (! empty($v[$k])) {
                $q->where($k, $v[$k]);
            }
        }
        if (! empty($v['category'])) {
            $cats = array_values(array_intersect(explode(',', $v['category']), ActivityLog::CATEGORIES));
            $q->whereIn('category', $cats ?: ['-']);
        }
        if (! empty($v['since'])) {
            $q->where('timestamp_utc', '>=', Time::db(Time::parse($v['since'])));
        }
        if (! empty($v['until'])) {
            $q->where('timestamp_utc', '<=', Time::db(Time::parse($v['until'])));
        }
        if (! empty($v['q'])) {
            $like = '%'.str_replace(['%', '_'], ['\%', '\_'], $v['q']).'%';
            $q->where(fn ($w) => $w->where('action', 'like', $like)->orWhere('path', 'like', $like)
                ->orWhere('filename', 'like', $like)->orWhere('module', 'like', $like));
        }

        return $q;
    }

    private static function row(object $e): array
    {
        return ['id' => (int) $e->id, 'timestamp_utc' => Time::iso($e->timestamp_utc), 'username' => $e->username,
            'role' => $e->role, 'category' => $e->category, 'module' => $e->module, 'action' => $e->action,
            'method' => $e->method, 'path' => $e->path, 'status' => (int) $e->status,
            'duration_ms' => $e->duration_ms === null ? null : (float) $e->duration_ms, 'ip' => $e->ip,
            'user_agent' => $e->user_agent, 'filename' => $e->filename,
            'bytes' => $e->bytes === null ? null : (int) $e->bytes, 'content_sha256' => $e->content_sha256,
            'detail' => Canonical::decode($e->detail) ?? new \stdClass, 'event_hash' => $e->event_hash];
    }

    /** GET /api/admin/activity */
    public function index(Request $request)
    {
        $limit = min(max((int) $request->query('limit', 200), 1), 1000);
        $offset = max((int) $request->query('offset', 0), 0);
        $q = $this->filtered($request);
        $total = (clone $q)->count();

        return ['total' => $total, 'limit' => $limit, 'offset' => $offset,
            'items' => $q->orderByDesc('id')->offset($offset)->limit($limit)->get()->map(fn ($e) => self::row($e))->all()];
    }

    /** GET /api/admin/activity/summary: one row per user account with presence and per-category counts. */
    public function summary()
    {
        $now = Time::now();
        $dayAgo = Time::db($now->modify('-24 hours'));
        $tot = $day = [];
        foreach (DB::table('activity_event')->select('username', 'category', DB::raw('count(*) as n'))
            ->groupBy('username', 'category')->get() as $r) {
            $tot[$r->username][$r->category] = (int) $r->n;
        }
        foreach (DB::table('activity_event')->where('timestamp_utc', '>=', $dayAgo)
            ->select('username', 'category', DB::raw('count(*) as n'))->groupBy('username', 'category')->get() as $r) {
            $day[$r->username][$r->category] = (int) $r->n;
        }
        $presence = DB::table('user_presence')->get()->keyBy('username');
        $recentDl = [];
        foreach (DB::table('activity_event')->where('category', 'download')->orderByDesc('id')->limit(500)->get() as $r) {
            if (count($recentDl[$r->username] ?? []) < 5) {
                $recentDl[$r->username][] = ['timestamp_utc' => Time::iso($r->timestamp_utc), 'filename' => $r->filename,
                    'bytes' => $r->bytes === null ? null : (int) $r->bytes, 'content_sha256' => $r->content_sha256,
                    'module' => $r->module];
            }
        }
        $last = [];
        foreach (DB::table('activity_event')->whereIn('id', DB::table('activity_event')->selectRaw('max(id)')
            ->groupBy('username'))->get() as $r) {
            $last[$r->username] = ['timestamp_utc' => Time::iso($r->timestamp_utc), 'action' => $r->action,
                'module' => $r->module, 'category' => $r->category];
        }
        $users = DB::table('app_user')->orderBy('id')->get()->map(function ($u) use ($presence, $tot, $day, $recentDl, $last, $now) {
            $p = $presence[$u->username] ?? null;
            $seen = $p ? Time::parse($p->last_seen_utc) : null;
            $in = $p ? Time::parse($p->last_login_utc) : null;
            $out = $p ? Time::parse($p->last_logout_utc) : null;
            $online = $seen && $u->is_active && ($now->getTimestamp() - $seen->getTimestamp()) <= self::ONLINE_SECONDS
                && ! ($out && (! $in || $out >= $in));

            return ['id' => (int) $u->id, 'username' => $u->username, 'role' => $u->role, 'is_active' => (bool) $u->is_active,
                'online' => (bool) $online, 'last_seen_utc' => Time::iso($seen), 'last_login_utc' => Time::iso($in),
                'last_logout_utc' => Time::iso($out), 'last_ip' => $p->last_ip ?? null, 'last_page' => $p->last_page ?? null,
                'counts_total' => (object) ($tot[$u->username] ?? []), 'counts_24h' => (object) ($day[$u->username] ?? []),
                'recent_downloads' => $recentDl[$u->username] ?? [], 'last_action' => $last[$u->username] ?? null];
        })->all();

        return ['now_utc' => Time::iso($now), 'online_window_s' => self::ONLINE_SECONDS, 'users' => $users,
            'online' => count(array_filter($users, fn ($u) => $u['online'])),
            'events_total' => DB::table('activity_event')->count(),
            'events_24h' => DB::table('activity_event')->where('timestamp_utc', '>=', $dayAgo)->count(),
            'categories' => ActivityLog::CATEGORIES];
    }

    /** GET /api/admin/activity/verify */
    public function verify()
    {
        return ActivityLog::verify();
    }

    /** GET /api/admin/activity/export.csv (same filters as index, ≤ 50 000 rows). */
    public function export(Request $request)
    {
        $cols = ['id', 'timestamp_utc', 'username', 'role', 'category', 'module', 'action', 'method', 'path', 'status',
            'duration_ms', 'ip', 'filename', 'bytes', 'content_sha256', 'detail', 'event_hash'];
        $fh = fopen('php://temp', 'w+');
        fputcsv($fh, $cols, ',', '"', '');
        foreach ($this->filtered($request)->orderBy('id')->limit(50000)->cursor() as $e) {
            $r = self::row($e);
            $r['detail'] = Canonical::encode($r['detail']);
            fputcsv($fh, array_map(fn ($c) => self::cell($r[$c]), $cols), ',', '"', '');
        }
        rewind($fh);
        $csv = stream_get_contents($fh);
        fclose($fh);
        $name = 'cellguard-activity-'.Time::now()->format('Ymd\THis\Z').'.csv';

        return response($csv, 200, ['Content-Type' => 'text/csv; charset=utf-8',
            'Content-Disposition' => 'attachment; filename="'.$name.'"']);
    }

    /** Neutralise spreadsheet formula injection (=, +, -, @ at the start of a cell). */
    private static function cell(mixed $v): string
    {
        $s = $v === null ? '' : (string) $v;

        return preg_match('/^[=+\-@\t\r]/', $s) && ! is_numeric($s) ? "'".$s : $s;
    }
}
