<?php

namespace App\Services;

use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;
use Symfony\Component\HttpFoundation\Response;

/**
 * Private channel to the Python scientific engine (FastAPI).
 *
 * Forwards the caller's bearer token unchanged (the engine re-validates it and enforces the
 * same RBAC), plus the shared X-Gateway-Token so the engine rejects anything that did not come
 * through the gateway, plus the client IP and request id for the engine's audit/log lines.
 */
class EngineClient
{
    private const PASS_RESPONSE_HEADERS = ['content-type', 'content-disposition', 'x-manifest-sha256'];

    private function headers(Request $request): array
    {
        $h = ['X-Request-ID' => $request->headers->get('X-Request-ID', ''), 'Accept' => $request->headers->get('Accept', '*/*')];
        if ($token = config('cellguard.gateway_token')) {
            $h['X-Gateway-Token'] = $token;
            $h['X-Gateway-Client-IP'] = $request->ip() ?? 'unknown';
        }
        if ($auth = $request->headers->get('Authorization')) {
            $h['Authorization'] = $auth;
        }
        if ($dev = $request->headers->get('X-Device-Token')) {
            $h['X-Device-Token'] = $dev; // live sensors; verified (hash lookup) by the engine
        }

        return $h;
    }

    public function forward(Request $request, string $path): Response
    {
        $url = config('cellguard.engine_url').'/'.ltrim($path, '/');
        $pending = Http::withHeaders($this->headers($request))
            ->timeout((int) config('cellguard.engine_timeout'))->withOptions(['allow_redirects' => false]);
        if ($qs = $request->getQueryString()) {
            $url .= '?'.$qs;
        }
        $method = strtoupper($request->method());
        try {
            if ($request->allFiles() || str_starts_with((string) $request->headers->get('Content-Type'), 'multipart/form-data')) {
                // PHP has already parsed multipart bodies; rebuild them for the engine.
                foreach ($request->allFiles() as $name => $file) {
                    foreach (is_array($file) ? $file : [$file] as $f) {
                        $pending = $pending->attach($name, fopen($f->getRealPath(), 'rb'), $f->getClientOriginalName());
                    }
                }
                $resp = $pending->asMultipart()->send($method, $url, ['multipart' => $this->formFields($request->post())]);
            } elseif (in_array($method, ['GET', 'HEAD', 'DELETE'], true)) {
                $resp = $pending->send($method, $url);
            } else {
                $resp = $pending->withBody($request->getContent(), $request->headers->get('Content-Type', 'application/json'))
                    ->send($method, $url);
            }
        } catch (ConnectionException) {
            return response()->json(['detail' => 'scientific engine unavailable'], 502);
        }
        $out = response($resp->body(), $resp->status());
        foreach (self::PASS_RESPONSE_HEADERS as $h) {
            if ($resp->header($h) !== '') {
                $out->headers->set($h, $resp->header($h));
            }
        }

        return $out;
    }

    private function formFields(array $post): array
    {
        $fields = [];
        foreach ($post as $k => $v) {
            $fields[] = ['name' => $k, 'contents' => is_scalar($v) ? (string) $v : json_encode($v)];
        }

        return $fields;
    }

    public function health(): array
    {
        try {
            $r = Http::timeout(3)->get(config('cellguard.engine_url').'/api/health');

            return $r->successful() ? $r->json() + ['reachable' => true] : ['reachable' => true, 'status' => 'degraded', 'http' => $r->status()];
        } catch (ConnectionException) {
            return ['reachable' => false, 'status' => 'down'];
        }
    }
}
