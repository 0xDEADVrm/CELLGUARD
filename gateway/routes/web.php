<?php

use App\Http\Controllers\SpaController;
use Illuminate\Support\Facades\Route;

// React single-page app (client-side routes fall back to index.html). /api/* never reaches here.
Route::get('{path?}', SpaController::class)->where('path', '^(?!api(/|$)).*');
