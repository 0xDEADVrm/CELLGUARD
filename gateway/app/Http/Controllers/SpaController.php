<?php

namespace App\Http\Controllers;

use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\BinaryFileResponse;

/** Serves the React production build (frontend/dist) for local runs; nginx does this in Docker. */
class SpaController
{
    private const TYPES = ['js' => 'text/javascript', 'css' => 'text/css', 'svg' => 'image/svg+xml', 'png' => 'image/png',
        'ico' => 'image/x-icon', 'json' => 'application/json', 'woff2' => 'font/woff2', 'html' => 'text/html; charset=utf-8',
        'map' => 'application/json', 'txt' => 'text/plain'];

    public function __invoke(Request $request, string $path = '')
    {
        $root = realpath((string) config('cellguard.frontend_dist'));
        if (! $root || ! is_file("$root/index.html")) {
            return response('Frontend build not found: run `npm run build` in frontend/ (or use the Vite dev server).', 404)
                ->header('Content-Type', 'text/plain');
        }
        $file = $path !== '' ? realpath("$root/$path") : false;
        if ($file && str_starts_with($file, $root.DIRECTORY_SEPARATOR) && is_file($file)) {
            $ext = strtolower(pathinfo($file, PATHINFO_EXTENSION));
            $resp = new BinaryFileResponse($file, 200, ['Content-Type' => self::TYPES[$ext] ?? 'application/octet-stream']);
            if (str_starts_with($path, 'assets/')) {
                $resp->headers->set('Cache-Control', 'public, max-age=31536000, immutable');
            }

            return $resp;
        }

        return response(file_get_contents("$root/index.html"), 200,
            ['Content-Type' => 'text/html; charset=utf-8', 'Cache-Control' => 'no-cache']);
    }
}
