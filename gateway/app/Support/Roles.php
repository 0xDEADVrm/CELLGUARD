<?php

namespace App\Support;

/** Hierarchical RBAC, identical to the engine: viewer < analyst < investigator < admin. */
final class Roles
{
    public const RANK = ['viewer' => 0, 'analyst' => 1, 'investigator' => 2, 'admin' => 3];

    public static function atLeast(?string $role, string $min): bool
    {
        return (self::RANK[$role ?? ''] ?? -1) >= self::RANK[$min];
    }
}
