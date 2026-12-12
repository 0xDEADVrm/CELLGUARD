<?php

namespace App\Http\Controllers\Api;

use App\Support\Alerts;
use App\Support\HashChain;
use App\Support\Time;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use RuntimeException;

/**
 * Digital forensics & evidence management (Module 9), implemented natively in the gateway.
 *
 * Evidence files are written once (exclusive create, fsync, chmod 0440) to the evidence store
 * shared with the engine; SHA-256 is computed at acquisition and re-verified on demand; every
 * action appends to the per-item hash-chained custody log and the global audit log.
 *
 * A SHA-256 match shows only that the stored bytes equal the bytes hashed at acquisition. It
 * does not establish authorship, truth of content or legal admissibility (see
 * docs/LEGAL_AND_ETHICS.md — Bharatiya Sakshya Adhiniyam, 2023 §63 certificate).
 *
 * PDF case reports and signed export bundles are rendered by the engine (ReportLab + Ed25519);
 * those two routes are forwarded and the engine writes their custody/audit entries.
 */
class ForensicsController extends ApiController
{
    public const TOOL_NAME = 'CELLGUARD gateway (Laravel)';

    private const LOCK_CASE = 0x43474353; // "CGCS"

    // ------------------------------------------------------------ serialisers

    public static function evidenceArray(object $e): array
    {
        return ['id' => (int) $e->id, 'evidence_number' => $e->evidence_number, 'description' => $e->description,
            'source' => $e->source, 'collection_method' => $e->collection_method,
            'tool' => $e->tool_name.' '.$e->tool_version, 'time_source' => $e->time_source,
            'original_filename' => $e->original_filename, 'size_bytes' => (int) $e->size_bytes, 'sha256' => $e->hash_sha256,
            'acquired_at' => Time::iso($e->acquired_at), 'acquired_by' => $e->acquired_by, 'limitations' => $e->limitations,
            'data_status' => $e->data_status];
    }

    private function caseArray(object $c, bool $full = false): array
    {
        $evidence = DB::table('evidence_item')->where('case_id', $c->id)->orderBy('id')->get();
        $d = ['id' => (int) $c->id, 'case_number' => $c->case_number, 'title' => $c->title, 'purpose' => $c->purpose,
            'authorization_ref' => $c->authorization_ref, 'scope' => $c->scope, 'investigator_role' => $c->investigator_role,
            'created_by' => $c->created_by, 'created_at' => Time::iso($c->created_at), 'status' => $c->status,
            'evidence_count' => $evidence->count()];
        if ($full) {
            $d['evidence'] = $evidence->map(fn ($e) => self::evidenceArray($e))->all();
            $d['notes'] = DB::table('case_note')->where('case_id', $c->id)->orderBy('id')->get()
                ->map(fn ($n) => ['id' => (int) $n->id, 'author' => $n->author, 'text' => $n->text,
                    'created_at' => Time::iso($n->created_at)])->all();
        }

        return $d;
    }

    private function caseOr404(int $id): object
    {
        return DB::table('case_record')->find($id) ?? $this->abort(404, 'case not found');
    }

    // ------------------------------------------------------------------ cases

    public function storeCase(Request $request)
    {
        $b = $request->validate([
            'title' => 'required|string|min:3|max:255', 'purpose' => 'required|string|min:3|max:4000',
            'authorization_ref' => 'required|string|min:3|max:255', 'scope' => 'required|string|min:3|max:4000',
        ]);
        $u = $this->user($request);
        $id = DB::transaction(function () use ($b, $u) {
            HashChain::lock(self::LOCK_CASE);
            $n = DB::table('case_record')->count() + 1;

            return DB::table('case_record')->insertGetId([
                'case_number' => sprintf('CG-%s-%04d', Time::now()->format('Y'), $n), 'title' => $b['title'],
                'purpose' => $b['purpose'], 'authorization_ref' => $b['authorization_ref'], 'scope' => $b['scope'],
                'investigator_role' => $u->role, 'created_by' => $u->username, 'created_at' => Time::db(Time::now()),
                'status' => 'open']);
        });
        $c = DB::table('case_record')->find($id);
        HashChain::audit($u->username, 'create_case', 'case_record', $id, 'success', ['case_number' => $c->case_number]);

        return $this->caseArray($c, true);
    }

    public function indexCases()
    {
        return DB::table('case_record')->orderByDesc('id')->get()->map(fn ($c) => $this->caseArray($c))->all();
    }

    public function showCase(Request $request, int $id)
    {
        $c = $this->caseOr404($id);
        $d = $this->caseArray($c, true);
        $d['alerts'] = DB::table('alert')->where('case_id', $c->id)->get()->map(fn ($a) => [
            'id' => (int) $a->id, 'title' => $a->title, 'severity' => $a->severity, 'category' => $a->category,
            'classification' => $a->classification, 'disposition' => $a->disposition])->all();
        HashChain::audit($this->user($request)->username, 'view_case', 'case_record', $c->id);

        return $d;
    }

    public function updateCase(Request $request, int $id)
    {
        $b = $request->validate(['status' => 'required|in:open,under_review,closed']);
        $u = $this->user($request);
        $c = $this->caseOr404($id);
        $old = $c->status;
        DB::table('case_record')->where('id', $id)->update(['status' => $b['status']]);
        HashChain::audit($u->username, 'case_status', 'case_record', $id, 'success', ['from' => $old, 'to' => $b['status']]);
        if ($old !== $b['status']) {
            Alerts::create(['category' => 'FORENSICS', 'severity' => 'low',
                'title' => "Case {$c->case_number} status: $old → {$b['status']}",
                'explanation' => 'Forensic case update (informational).', 'detector' => 'case_workflow',
                'detector_version' => '1.0', 'score_kind' => 'rule', 'confidence' => 'high',
                'recommended_action' => 'None required; for awareness.',
                'telemetry' => ['case_number' => $c->case_number, 'from' => $old, 'to' => $b['status'], 'by' => $u->username],
                'data_status' => 'DERIVED', 'case_id' => $id]);
        }

        return $this->caseArray(DB::table('case_record')->find($id));
    }

    public function addNote(Request $request, int $id)
    {
        $b = $request->validate(['text' => 'required|string|min:1|max:10000']);
        $u = $this->user($request);
        $c = $this->caseOr404($id);
        $now = Time::now();
        $nid = DB::table('case_note')->insertGetId(['case_id' => $c->id, 'author' => $u->username, 'text' => $b['text'],
            'created_at' => Time::db($now)]);
        HashChain::audit($u->username, 'add_note', 'case_record', $c->id);

        return ['id' => $nid, 'author' => $u->username, 'text' => $b['text'], 'created_at' => Time::iso($now)];
    }

    // --------------------------------------------------------------- evidence

    /** Write-once acquisition; returns the new evidence_item id. Runs inside a transaction. */
    private function acquire(object $case, string $data, string $originalName, string $description, string $source,
        string $method, string $actor, string $limitations, string $dataStatus): int
    {
        $digest = hash('sha256', $data);
        $n = DB::table('evidence_item')->where('case_id', $case->id)->count() + 1;
        $number = sprintf('%s-E%03d', $case->case_number, $n);
        $dir = rtrim(config('cellguard.evidence_dir'), '/').'/'.$case->case_number;
        if (! is_dir($dir) && ! mkdir($dir, 0750, true) && ! is_dir($dir)) {
            throw new RuntimeException('cannot create evidence directory');
        }
        $safe = substr(preg_replace('/[^A-Za-z0-9._-]/', '', basename($originalName)), 0, 80) ?: 'evidence.bin';
        $path = "$dir/{$number}__$safe";
        $old = umask(0077);
        $fh = @fopen($path, 'xb'); // O_CREAT|O_EXCL: never overwrite an existing original
        umask($old);
        if ($fh === false) {
            throw new RuntimeException('evidence path already exists (write-once)');
        }
        fwrite($fh, $data);
        fflush($fh);
        fsync($fh);
        fclose($fh);
        chmod($path, 0440); // read-only original
        if (hash_file('sha256', $path) !== $digest) {
            throw new RuntimeException('hash mismatch immediately after write');
        }
        $id = DB::table('evidence_item')->insertGetId([
            'evidence_number' => $number, 'case_id' => $case->id, 'description' => $description, 'source' => $source,
            'collection_method' => $method, 'tool_name' => self::TOOL_NAME, 'tool_version' => config('cellguard.version'),
            'time_source' => 'system clock (UTC)', 'original_filename' => $originalName, 'file_uri' => $path,
            'size_bytes' => strlen($data), 'hash_sha256' => $digest, 'acquired_at' => Time::db(Time::now()),
            'acquired_by' => $actor, 'limitations' => $limitations, 'data_status' => $dataStatus]);
        HashChain::custody($id, $actor, 'acquired', "Acquired via $method; stored read-only", $digest);

        return $id;
    }

    public function uploadEvidence(Request $request, int $id)
    {
        $maxKb = (int) config('cellguard.max_upload_mb') * 1024;
        $b = $request->validate([
            'file' => "required|file|max:$maxKb", 'description' => 'required|string|min:3',
            'source' => 'required|string|min:3|max:255', 'collection_method' => 'required|string|min:3|max:255',
            'limitations' => 'nullable|string', 'data_status' => 'nullable|in:VERIFIED_SOURCE,DERIVED,ESTIMATED,SIMULATED',
        ]);
        $u = $this->user($request);
        $c = $this->caseOr404($id);
        if ($c->status === 'closed') {
            $this->abort(409, 'case is closed');
        }
        $file = $request->file('file');
        $data = file_get_contents($file->getRealPath());
        $eid = DB::transaction(fn () => $this->acquire($c, $data, $file->getClientOriginalName() ?: 'evidence.bin',
            $b['description'], $b['source'], $b['collection_method'], $u->username, $b['limitations'] ?? '',
            $b['data_status'] ?? 'SIMULATED'));
        $e = DB::table('evidence_item')->find($eid);
        HashChain::audit($u->username, 'acquire_evidence', 'evidence_item', $eid, 'success', ['sha256' => $e->hash_sha256]);

        return self::evidenceArray($e);
    }

    public function evidenceFromAlert(Request $request, int $id, int $alertId)
    {
        $u = $this->user($request);
        $c = $this->caseOr404($id);
        $a = DB::table('alert')->find($alertId) ?? $this->abort(404, 'alert not found');
        $snap = Alerts::toArray($a);
        $snapshot = ['alert_id' => $snap['id'], 'created_at' => $snap['created_at'], 'category' => $a->category,
            'severity' => $a->severity, 'title' => $a->title, 'classification' => $a->classification, 'score' => $snap['score'],
            'score_kind' => $a->score_kind, 'confidence' => $a->confidence, 'explanation' => $a->explanation,
            'telemetry' => $snap['telemetry'], 'evidence_refs' => $snap['evidence_refs'], 'detector' => $a->detector,
            'detector_version' => $a->detector_version, 'data_status' => $a->data_status,
            'snapshot_taken_at' => Time::iso(Time::now())];
        // v2.4: preserve the raw sensor records (as sent, with SHA-256) and the original timestamps they refer to.
        foreach ((array) $snap['evidence_refs'] as $ref) {
            $ref = (array) $ref;
            if (($ref['type'] ?? null) === 'live_raw_record' && ! empty($ref['id'])) {
                $r = DB::table('live_raw_record')->find((int) $ref['id']);
                if ($r) {
                    $snapshot['raw_records'][] = ['raw_record_id' => (int) $r->id, 'sha256' => $r->sha256,
                        'received_at' => Time::iso($r->received_at), 'event_id' => $r->event_id, 'payload' => $r->payload];
                }
            }
            if (($ref['type'] ?? null) === 'live_cell_observation' && ! empty($ref['id'])) {
                $o = DB::table('live_cell_observation')->find((int) $ref['id']);
                if ($o) {
                    $snapshot['observations'][] = ['id' => (int) $o->id, 'observed_at_device' => Time::iso($o->observed_at),
                        'received_at_server' => Time::iso($o->received_at), 'event_id' => $o->event_id,
                        'seq' => $o->seq === null ? null : (int) $o->seq, 'measurement_source' => $o->measurement_source,
                        'location_source' => $o->location_source,
                        'raw_record_id' => $o->raw_record_id === null ? null : (int) $o->raw_record_id];
                }
            }
        }
        ksort($snapshot);
        $data = json_encode($snapshot, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION | JSON_THROW_ON_ERROR);
        $eid = DB::transaction(function () use ($c, $a, $data, $u) {
            $eid = $this->acquire($c, $data, "alert-{$a->id}.json", "Snapshot of alert #{$a->id}: {$a->title}",
                "CELLGUARD alert store (detector {$a->detector})", 'Application export of alert record + telemetry',
                $u->username, 'Derived record; refers to underlying telemetry/captures listed in evidence_refs.', $a->data_status);
            DB::table('alert')->where('id', $a->id)->update(['case_id' => $c->id]);

            return $eid;
        });
        HashChain::audit($u->username, 'evidence_from_alert', 'evidence_item', $eid, 'success', ['alert_id' => (int) $a->id]);

        return self::evidenceArray(DB::table('evidence_item')->find($eid));
    }

    public function verify(Request $request, int $evidenceId)
    {
        $u = $this->user($request);
        $e = DB::table('evidence_item')->find($evidenceId) ?? $this->abort(404, 'evidence not found');
        clearstatcache(true, $e->file_uri);
        if (! is_file($e->file_uri)) {
            $r = ['match' => false, 'reason' => 'file missing', 'expected' => $e->hash_sha256, 'actual' => null];
        } else {
            $actual = hash_file('sha256', $e->file_uri);
            $r = ['match' => hash_equals($e->hash_sha256, $actual), 'expected' => $e->hash_sha256, 'actual' => $actual,
                'read_only' => (fileperms($e->file_uri) & 0222) === 0];
        }
        HashChain::custody((int) $e->id, $u->username, 'verified', $r['match'] ? 'match' : 'MISMATCH', $r['actual']);
        $r['verified_at'] = Time::iso(Time::now());
        $r['note'] = 'Integrity relative to the acquisition hash only; does not establish authorship, truth of '
            .'content, or admissibility.';
        $r['custody_chain'] = HashChain::verifyCustody((int) $e->id);
        HashChain::audit($u->username, 'verify_evidence', 'evidence_item', $e->id, 'success', ['match' => $r['match']]);
        if (! $r['match'] || ! $r['custody_chain']['valid']) {
            $tele = ['evidence_id' => (int) $e->id] + array_diff_key($r, ['custody_chain' => 1])
                + ['custody_chain_valid' => $r['custody_chain']['valid']];
            Alerts::create(['category' => 'FORENSICS', 'severity' => 'critical',
                'title' => "Evidence integrity failure: {$e->evidence_number}",
                'explanation' => 'Re-computed SHA-256 differs from the acquisition hash or the custody chain is broken. '
                    .'The stored copy can no longer be shown to be unaltered.',
                'detector' => 'evidence_verify', 'detector_version' => '1.0', 'score_kind' => 'rule', 'confidence' => 'high',
                'recommended_action' => 'Freeze the case, preserve the storage volume, review custody and audit logs.',
                'telemetry' => $tele, 'data_status' => 'DERIVED', 'case_id' => (int) $e->case_id]);
        }

        return $r;
    }

    public function custody(int $evidenceId)
    {
        $evs = DB::table('custody_event')->where('evidence_id', $evidenceId)->orderBy('id')->get();

        return ['events' => $evs->map(fn ($c) => ['id' => (int) $c->id, 'actor' => $c->actor, 'action' => $c->action,
            'timestamp_utc' => Time::iso($c->timestamp_utc), 'notes' => $c->notes, 'hash_at_event' => $c->hash_at_event,
            'previous_event_hash' => $c->previous_event_hash, 'event_hash' => $c->event_hash])->all(),
            'chain' => HashChain::verifyCustody($evidenceId)];
    }
}
