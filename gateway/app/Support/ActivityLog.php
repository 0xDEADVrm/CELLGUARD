<?php

namespace App\Support;

use Illuminate\Support\Facades\DB;

/**
 * Per-user activity trail (what each user opened, analysed, downloaded, uploaded and changed),
 * hash-chained like the audit log so that deleted or edited rows are detectable:
 *
 *   event_hash = SHA-256( previous_event_hash || canonical_json(record) )
 *   record = {username, role, category, module, action, method, path, status, filename,
 *             content_sha256, detail, ts}
 *
 * backend/app/core/activity.py verifies the same chain in Python.
 */
final class ActivityLog
{
    public const LOCK_ACTIVITY = 0x43474143; // "CGAC"

    public const CATEGORIES = ['page', 'view', 'analyze', 'download', 'upload', 'modify', 'login', 'logout', 'denied'];

    /** API path prefix → dashboard module. */
    public const MODULES = [
        'network' => 'Tower Map & Cells', 'signal' => 'Signal Analytics', 'spectrum' => 'Frequency Monitor',
        'rf' => 'RF Simulator / Polarization', 'crypto' => 'Encryption Center', 'security' => 'MITM & Security Monitor',
        'anomaly' => 'AI Anomaly Detection', 'localization' => 'Source Localization', 'lab' => 'Attack & Defense Lab',
        'forensics' => 'Digital Forensics', 'alerts' => 'Alert Center', 'reports' => 'Reports',
        'admin' => 'Settings & Admin', 'overview' => 'Overview', 'live' => 'Live Monitor', 'auth' => 'Authentication',
        'activity' => 'User Activity', 'gateway' => 'System', 'field' => 'Field Validation',
    ];

    /** SPA route → page name (page-view beacons). */
    public const PAGES = [
        '/' => 'Overview', '/map' => 'Cellular Tower Map', '/cell' => 'Cell Information', '/signal' => 'Signal Analytics',
        '/spectrum' => 'Frequency Monitor', '/rf' => 'RF Simulator', '/polarization' => 'Polarization Analysis',
        '/crypto' => 'Encryption Center', '/security' => 'MITM & Security Monitor', '/anomaly' => 'AI Anomaly Detection',
        '/localization' => 'Source Localization', '/lab' => 'Attack & Defense Lab', '/forensics' => 'Digital Forensics',
        '/alerts' => 'Alert Center', '/reports' => 'Reports', '/admin' => 'Settings & Admin', '/live' => 'Live Monitor',
        '/activity' => 'User Activity', '/field' => 'Field Validation', '/baselines' => 'Network Baselines',
    ];

    public static function record(array $e, mixed $ts): array
    {
        return ['username' => $e['username'], 'role' => $e['role'], 'category' => $e['category'],
            'module' => $e['module'], 'action' => $e['action'], 'method' => $e['method'], 'path' => $e['path'],
            'status' => $e['status'], 'filename' => $e['filename'], 'content_sha256' => $e['content_sha256'],
            'detail' => $e['detail'], 'ts' => Time::iso($ts)];
    }

    /** Append one event. $e keys: username, role, category, module, action, method, path, status, and optional
     * filename, content_sha256, bytes, duration_ms, ip, user_agent, detail. */
    public static function append(array $e): int
    {
        $e += ['filename' => null, 'content_sha256' => null, 'bytes' => null, 'duration_ms' => null, 'ip' => null,
            'user_agent' => null, 'detail' => new \stdClass];
        $e['detail'] = ($e['detail'] === [] || $e['detail'] === null) ? new \stdClass : $e['detail'];
        $e['path'] = mb_substr($e['path'], 0, 255);
        $e['action'] = mb_substr($e['action'], 0, 128);

        return DB::transaction(function () use ($e) {
            HashChain::lock(self::LOCK_ACTIVITY);
            $prev = DB::table('activity_event')->orderByDesc('id')->value('event_hash') ?? HashChain::GENESIS;
            $ts = Time::now();

            return (int) DB::table('activity_event')->insertGetId([
                'timestamp_utc' => Time::db($ts), 'username' => $e['username'], 'role' => $e['role'],
                'category' => $e['category'], 'module' => $e['module'], 'action' => $e['action'], 'method' => $e['method'],
                'path' => $e['path'], 'status' => $e['status'], 'duration_ms' => $e['duration_ms'], 'ip' => $e['ip'],
                'user_agent' => $e['user_agent'] === null ? null : mb_substr($e['user_agent'], 0, 255),
                'filename' => $e['filename'], 'bytes' => $e['bytes'], 'content_sha256' => $e['content_sha256'],
                'detail' => Canonical::encode($e['detail']), 'previous_event_hash' => $prev,
                'event_hash' => HashChain::hash($prev, self::record($e, $ts)),
            ]);
        });
    }

    public static function verify(): array
    {
        $prev = HashChain::GENESIS;
        $n = 0;
        foreach (DB::table('activity_event')->orderBy('id')->cursor() as $r) {
            $n++;
            $e = ['username' => $r->username, 'role' => $r->role, 'category' => $r->category, 'module' => $r->module,
                'action' => $r->action, 'method' => $r->method, 'path' => $r->path, 'status' => (int) $r->status,
                'filename' => $r->filename, 'content_sha256' => $r->content_sha256,
                'detail' => Canonical::decode($r->detail) ?? new \stdClass];
            if ($r->previous_event_hash !== $prev || HashChain::hash($prev, self::record($e, $r->timestamp_utc)) !== $r->event_hash) {
                return ['valid' => false, 'broken_at_id' => (int) $r->id, 'checked' => $n];
            }
            $prev = $r->event_hash;
        }

        return ['valid' => true, 'broken_at_id' => null, 'checked' => $n, 'head' => $prev];
    }

    /** Remove secrets and bulky values before anything request-derived is stored. */
    public static function redact(mixed $v, int $depth = 0): mixed
    {
        if (is_array($v)) {
            if ($depth >= 3) {
                return '['.count($v).' items]';
            }
            if (array_is_list($v) && count($v) > 10) {
                return '['.count($v).' items]';
            }
            $out = [];
            foreach ($v as $k => $x) {
                $out[$k] = (is_string($k) && preg_match('/pass|token|secret|key|plaintext|ciphertext|message|private|nonce|aad|signature|credential|authorization/i', $k))
                    ? '[redacted]' : self::redact($x, $depth + 1);
            }

            return array_is_list($out) ? $out : (object) $out;
        }
        if (is_string($v)) {
            return mb_strlen($v) > 120 ? mb_substr($v, 0, 119).'…' : $v;
        }
        if (is_float($v) && ! is_finite($v)) {
            return null;
        }

        return $v;
    }

    public static function touchPresence(string $username, ?string $role, ?string $ip, ?string $page = null,
        ?string $event = null): void
    {
        $now = Time::db(Time::now());
        $row = ['username' => $username, 'role' => $role, 'last_seen_utc' => $now, 'last_ip' => $ip];
        $update = ['role', 'last_seen_utc', 'last_ip'];
        if ($page !== null) {
            $row['last_page'] = mb_substr($page, 0, 255);
            $update[] = 'last_page';
        }
        if ($event === 'login') {
            $row['last_login_utc'] = $now;
            $update[] = 'last_login_utc';
        } elseif ($event === 'logout') {
            $row['last_logout_utc'] = $now;
            $update[] = 'last_logout_utc';
        }
        DB::table('user_presence')->upsert([$row], ['username'], $update);
    }
}
