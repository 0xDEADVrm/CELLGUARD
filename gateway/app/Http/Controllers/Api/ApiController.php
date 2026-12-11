<?php

namespace App\Http\Controllers\Api;

use Illuminate\Http\Request;
use Symfony\Component\HttpKernel\Exception\HttpException;

abstract class ApiController
{
    protected function user(Request $request): object
    {
        return $request->attributes->get('cg_user');
    }

    protected function abort(int $status, string $detail): never
    {
        throw new HttpException($status, $detail);
    }
}
