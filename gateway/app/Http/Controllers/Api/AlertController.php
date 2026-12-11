<?php

namespace App\Http\Controllers\Api;

use App\Support\Alerts;
use App\Support\HashChain;
use App\Support\Time;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

/**
 * Unified alert workflow (Module 10). Every alert starts as UNCLASSIFIED_OBSERVATION; only an
 * analyst disposition of "confirmed_incident" turns an observation into an incident.
 */
class AlertController extends ApiController
{
    public function index(Request $request)
    {
        $q = $request->validate([
            'severity' => 'nullable|string|max:200', 'category' => 'nullable|string|max:400',
            'status' => 'nullable|string|max:200', 'confidence' => 'nullable|string|max:200',
            'since' => 'nullable|date', 'limit' => 'nullable|integer|min:1|max:1000', 'offset' => 'nullable|integer|min:0',
        ]);
        $b = DB::table('alert');
        foreach (['severity', 'category', 'status', 'confidence'] as $col) {
            if (! empty($q[$col])) {
                $b->whereIn($col, explode(',', $q[$col]));
            }
        }
        if (! empty($q['since'])) {
            $b->where('created_at', '>=', Time::db(Time::parse($q['since'])));
        }
        $total = (clone $b)->count();
        $items = $b->orderByDesc('id')->offset((int) ($q['offset'] ?? 0))->limit((int) ($q['limit'] ?? 200))->get();

        return ['total' => $total, 'items' => $items->map(fn ($a) => Alerts::toArray($a))->all()];
    }

    public function stats()
    {
        $count = fn (string $col, array $keys) => array_combine($keys, array_map(
            fn ($k) => DB::table('alert')->where($col, $k)->count(), $keys));
        $cats = DB::table('alert')->distinct()->orderBy('category')->pluck('category')->all();

        return ['total' => DB::table('alert')->count(), 'open' => DB::table('alert')->where('status', 'open')->count(),
            'by_severity' => $count('severity', ['critical', 'high', 'medium', 'low']),
            'by_status' => $count('status', ['open', 'acknowledged', 'resolved']),
            'by_category' => $cats ? $count('category', $cats) : new \stdClass];
    }

    public function show(int $id)
    {
        $a = DB::table('alert')->find($id) ?? $this->abort(404, 'alert not found');

        return Alerts::toArray($a);
    }

    public function update(Request $request, int $id)
    {
        $body = $request->validate([
            'status' => 'nullable|in:open,acknowledged,resolved',
            'disposition' => 'nullable|in:true_positive,false_positive,benign,needs_more_data,confirmed_incident',
            'analyst_note' => 'nullable|string|max:5000',
        ]);
        DB::table('alert')->find($id) ?? $this->abort(404, 'alert not found');
        $changes = array_filter(array_intersect_key($body, array_flip(['status', 'disposition', 'analyst_note'])),
            fn ($v) => $v !== null);
        $upd = $changes;
        $d = $changes['disposition'] ?? null;
        if ($d === 'confirmed_incident') {
            $upd['classification'] = 'CONFIRMED_INCIDENT';
        } elseif (in_array($d, ['false_positive', 'benign'], true)) {
            $upd['classification'] = 'BENIGN_OR_FALSE_POSITIVE';
        } elseif ($d) {
            $upd['classification'] = 'SUSPICIOUS_OBSERVATION';
        }
        if ($upd) {
            DB::table('alert')->where('id', $id)->update($upd);
        }
        HashChain::audit($this->user($request)->username, 'update_alert', 'alert', $id, 'success', $changes);

        return Alerts::toArray(DB::table('alert')->find($id));
    }
}
