<?php

namespace App\Support;

use DateTimeImmutable;
use DateTimeInterface;
use DateTimeZone;
use Illuminate\Support\Facades\DB;

/** UTC timestamps, formatted exactly like the engine's app.core.timeutil.iso(). */
final class Time
{
    public static function now(): DateTimeImmutable
    {
        return new DateTimeImmutable('now', new DateTimeZone('UTC'));
    }

    /** Parse a value read from the shared database (SQLite stores naive UTC text). */
    public static function parse(DateTimeInterface|string|null $v): ?DateTimeImmutable
    {
        if ($v === null || $v === '') {
            return null;
        }
        $dt = $v instanceof DateTimeInterface
            ? DateTimeImmutable::createFromInterface($v)
            : new DateTimeImmutable($v, new DateTimeZone('UTC'));

        return $dt->setTimezone(new DateTimeZone('UTC'));
    }

    /** ISO-8601 with "Z"; microseconds only when non-zero (Python datetime.isoformat()). */
    public static function iso(DateTimeInterface|string|null $v): ?string
    {
        $dt = self::parse($v);
        if ($dt === null) {
            return null;
        }
        $us = (int) $dt->format('u');

        return $dt->format('Y-m-d\TH:i:s').($us ? sprintf('.%06d', $us) : '').'Z';
    }

    /** Value to bind for a DateTime(timezone=True) column, per driver. */
    public static function db(DateTimeInterface $dt): string
    {
        $dt = DateTimeImmutable::createFromInterface($dt)->setTimezone(new DateTimeZone('UTC'));

        // SQLAlchemy's SQLite dialect stores naive "YYYY-MM-DD HH:MM:SS.ffffff"; PostgreSQL gets timestamptz.
        return DB::connection()->getDriverName() === 'sqlite'
            ? $dt->format('Y-m-d H:i:s.u')
            : $dt->format('Y-m-d H:i:s.uP');
    }
}
