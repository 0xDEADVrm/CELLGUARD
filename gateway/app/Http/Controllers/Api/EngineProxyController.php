<?php

namespace App\Http\Controllers\Api;

use App\Services\EngineClient;
use Illuminate\Http\Request;

/** Everything the gateway does not implement natively is served by the Python engine. */
class EngineProxyController extends ApiController
{
    public function __invoke(Request $request, EngineClient $engine, string $path = '')
    {
        if (str_contains($path, '..')) {
            $this->abort(400, 'bad path');
        }

        return $engine->forward($request, 'api/'.$path);
    }
}
