<?php

namespace App\Http\Controllers\Api;

use App\Services\EngineClient;
use App\Support\Canonical;
use App\Support\HashChain;
use App\Support\Roles;
use App\Support\Time;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

/** User administration, audit-log review and health. Settings/system/overview are engine-served. */
class AdminController extends ApiController
{
    public function health(EngineClient $engine)
    {
        try {
            DB::select('SELECT 1');
            $db = true;
        } catch (\Throwable) {
            $db = false;
        }
        $eng = $engine->health();
        $ok = $db && ($eng['status'] ?? '') === 'ok';

        return ['status' => $ok ? 'ok' : 'degraded', 'component' => 'gateway', 'database' => $db,
            'version' => config('cellguard.version'), 'framework' => 'Laravel '.app()->version(), 'php' => PHP_VERSION,
            'engine' => $eng, 'time_utc' => Time::iso(Time::now())];
    }

    public function users()
    {
        return DB::table('app_user')->orderBy('id')->get()->map(fn ($u) => ['id' => (int) $u->id,
            'username' => $u->username, 'role' => $u->role, 'is_active' => (bool) $u->is_active,
            'created_at' => Time::iso($u->created_at)])->all();
    }

    public function createUser(Request $request)
    {
        $b = $request->validate([
            'username' => ['required', 'string', 'min:3', 'max:64', 'regex:/^[a-zA-Z0-9_.-]+$/'],
            'password' => 'required|string|min:12|max:256',
            'role' => 'required|in:viewer,analyst,investigator,admin',
        ]);
        if (DB::table('app_user')->where('username', $b['username'])->exists()) {
            $this->abort(409, 'username exists');
        }
        $id = DB::table('app_user')->insertGetId(['username' => $b['username'],
            'password_hash' => password_hash($b['password'], PASSWORD_ARGON2ID, config('cellguard.argon2')),
            'role' => $b['role'], 'is_active' => true, 'failed_logins' => 0, 'locked_until' => null,
            'created_at' => Time::db(Time::now())]);
        HashChain::audit($this->user($request)->username, 'create_user', 'user', $id, 'success', ['role' => $b['role']]);

        return ['id' => $id, 'username' => $b['username'], 'role' => $b['role']];
    }

    public function updateUser(Request $request, int $id)
    {
        $b = $request->validate(['role' => 'nullable|in:viewer,analyst,investigator,admin', 'is_active' => 'nullable|boolean']);
        $me = $this->user($request);
        $u = DB::table('app_user')->find($id) ?? $this->abort(404, 'user not found');
        $changes = array_filter(array_intersect_key($b, ['role' => 1, 'is_active' => 1]), fn ($v) => $v !== null);
        if (isset($changes['is_active'])) {
            $changes['is_active'] = (bool) $changes['is_active'];
        }
        if ($u->username === $me->username
            && (($changes['is_active'] ?? true) === false || (isset($changes['role']) && ! Roles::atLeast($changes['role'], 'admin')))) {
            $this->abort(400, 'cannot demote/disable yourself');
        }
        if ($changes) {
            DB::table('app_user')->where('id', $id)->update($changes);
        }
        HashChain::audit($me->username, 'update_user', 'user', $id, 'success', $changes);
        $u = DB::table('app_user')->find($id);

        return ['id' => (int) $u->id, 'username' => $u->username, 'role' => $u->role, 'is_active' => (bool) $u->is_active];
    }

    public function audit(Request $request)
    {
        $limit = min(max((int) $request->query('limit', 200), 1), 2000);

        return ['chain' => HashChain::verifyAudit(),
            'events' => DB::table('audit_event')->orderByDesc('id')->limit($limit)->get()->map(fn ($e) => [
                'id' => (int) $e->id, 'actor' => $e->actor, 'action' => $e->action, 'object_type' => $e->object_type,
                'object_id' => $e->object_id, 'outcome' => $e->outcome, 'detail' => Canonical::decode($e->detail) ?? new \stdClass,
                'timestamp_utc' => Time::iso($e->timestamp_utc), 'event_hash' => $e->event_hash])->all()];
    }
}
