<?php

namespace App\Support;

use InvalidArgumentException;
use stdClass;

/**
 * Canonical JSON identical, byte for byte, to the Python engine's
 * json.dumps(obj, sort_keys=True, separators=(",", ":")) with ensure_ascii=True
 * (backend/app/core/hashchain.py). Used for every hash-chained record so that
 * chains written by either process verify in the other.
 *
 *  - objects: stdClass or associative arrays; keys sorted by code point (strcmp on UTF-8
 *    gives the same order as Python for the ASCII keys used here)
 *  - lists: PHP list arrays (an empty PHP array encodes as [] — pass (object) [] for {})
 *  - strings: non-ASCII escaped as lowercase \uXXXX, "/" not escaped (matches Python)
 *  - floats: Python repr() — shortest round-trip digits (both languages use David Gay's dtoa,
 *    mode 0), fixed notation for 1e-4 <= |x| < 1e16, otherwise "1.5e-07"/"1e+16" style.
 *    Records written by the gateway carry only strings, integers, booleans and null, but
 *    engine-written audit details may contain floats and must still verify here.
 */
final class Canonical
{
    private const FLAGS = JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION | JSON_THROW_ON_ERROR;

    public static function encode(mixed $v): string
    {
        if ($v instanceof stdClass) {
            return self::object(get_object_vars($v));
        }
        if (is_array($v)) {
            return array_is_list($v)
                ? '['.implode(',', array_map([self::class, 'encode'], $v)).']'
                : self::object($v);
        }
        if ($v === null || is_bool($v) || is_int($v)) {
            return json_encode($v, self::FLAGS);
        }
        if (is_string($v)) {
            // Python's ensure_ascii escapes everything outside 0x20..0x7E, including DEL (0x7F).
            return str_replace("\x7f", '\u007f', json_encode($v, self::FLAGS));
        }
        if (is_float($v)) {
            if (! is_finite($v)) {
                throw new InvalidArgumentException('non-finite float in canonical JSON');
            }

            return self::pyFloat($v);
        }
        throw new InvalidArgumentException('unsupported type in canonical JSON: '.get_debug_type($v));
    }

    /** Python float repr(). */
    public static function pyFloat(float $f): string
    {
        if ($f == 0.0) {
            return fdiv(1.0, $f) < 0 ? '-0.0' : '0.0';
        }
        $prev = ini_set('serialize_precision', '-1'); // shortest round-trip digits
        $s = json_encode(abs($f), JSON_PRESERVE_ZERO_FRACTION);
        ini_set('serialize_precision', (string) $prev);
        [$mant, $exp] = str_contains($s, 'e') ? explode('e', $s) : [$s, '0'];
        [$int, $frac] = array_pad(explode('.', $mant), 2, '');
        $digits = $int.$frac;
        $point = strlen($int) + (int) $exp;          // value = 0.<digits> x 10^point
        $stripped = ltrim($digits, '0');
        $point -= strlen($digits) - strlen($stripped);
        $digits = rtrim($stripped, '0');
        $x = $point - 1;                              // scientific exponent
        $n = strlen($digits);
        if ($x >= -4 && $x < 16) {
            if ($point <= 0) {
                $out = '0.'.str_repeat('0', -$point).$digits;
            } elseif ($point >= $n) {
                $out = $digits.str_repeat('0', $point - $n).'.0';
            } else {
                $out = substr($digits, 0, $point).'.'.substr($digits, $point);
            }
        } else {
            $out = $digits[0].($n > 1 ? '.'.substr($digits, 1) : '').'e'.($x < 0 ? '-' : '+').sprintf('%02d', abs($x));
        }

        return ($f < 0 ? '-' : '').$out;
    }

    private static function object(array $a): string
    {
        $keys = array_map('strval', array_keys($a));
        $vals = array_values($a);
        $pairs = array_combine($keys, array_keys($keys));
        usort($keys, 'strcmp');
        $out = [];
        foreach ($keys as $k) {
            $out[] = self::encode($k).':'.self::encode($vals[$pairs[$k]]);
        }

        return '{'.implode(',', $out).'}';
    }

    /** Decode JSON from the database keeping objects as stdClass (so {} stays {}). */
    public static function decode(?string $json): mixed
    {
        if ($json === null || $json === '') {
            return null;
        }

        return json_decode($json, false, 512, JSON_THROW_ON_ERROR);
    }
}
