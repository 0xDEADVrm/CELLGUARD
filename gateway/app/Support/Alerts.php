<?php

namespace App\Support;

use Illuminate\Support\Facades\DB;

/** Alert creation/serialisation matching backend/app/services/alerts.py and api/alerts.py. */
final class Alerts
{
    public static function create(array $a): int
    {
        return (int) DB::table('alert')->insertGetId([
            'category' => $a['category'], 'severity' => $a['severity'], 'title' => mb_substr($a['title'], 0, 255),
            'classification' => 'UNCLASSIFIED_OBSERVATION', 'score' => $a['score'] ?? null,
            'score_kind' => $a['score_kind'] ?? 'rule', 'confidence' => $a['confidence'] ?? 'medium',
            'explanation' => $a['explanation'], 'recommended_action' => $a['recommended_action'] ?? '',
            'telemetry' => json_encode((object) ($a['telemetry'] ?? []), JSON_UNESCAPED_SLASHES),
            'evidence_refs' => json_encode(array_values($a['evidence_refs'] ?? []), JSON_UNESCAPED_SLASHES),
            'detector' => $a['detector'], 'detector_version' => $a['detector_version'],
            'data_status' => $a['data_status'] ?? 'SIMULATED', 'status' => 'open', 'disposition' => null,
            'analyst_note' => null, 'observation_start' => null, 'observation_end' => null,
            'created_at' => Time::db(Time::now()), 'case_id' => $a['case_id'] ?? null,
        ]);
    }

    public static function toArray(object $a): array
    {
        return ['id' => (int) $a->id, 'category' => $a->category, 'severity' => $a->severity, 'title' => $a->title,
            'classification' => $a->classification, 'score' => $a->score === null ? null : (float) $a->score,
            'score_kind' => $a->score_kind, 'confidence' => $a->confidence, 'explanation' => $a->explanation,
            'recommended_action' => $a->recommended_action, 'telemetry' => Canonical::decode($a->telemetry) ?? new \stdClass,
            'evidence_refs' => Canonical::decode($a->evidence_refs) ?? [], 'detector' => $a->detector,
            'detector_version' => $a->detector_version, 'data_status' => $a->data_status, 'status' => $a->status,
            'disposition' => $a->disposition, 'analyst_note' => $a->analyst_note, 'created_at' => Time::iso($a->created_at),
            'observation_start' => Time::iso($a->observation_start), 'observation_end' => Time::iso($a->observation_end),
            'case_id' => $a->case_id === null ? null : (int) $a->case_id];
    }
}
