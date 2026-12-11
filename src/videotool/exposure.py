"""Global exposure correction for decoded uint8 BGR video frames.

Exposure changes use the sRGB transfer function and the same linear-light
gain in every channel. This preserves neutral colours and, until clipping,
linear RGB colour ratios. It cannot reconstruct clipped image detail.
"""

import math

import numpy as np


def _decode_srgb(encoded):
    return np.where(encoded <= 0.04045, encoded / 12.92,
                    ((encoded + 0.055) / 1.055) ** 2.4)


def _encode_srgb(linear):
    return np.where(linear <= 0.0031308, linear * 12.92,
                    1.055 * np.power(linear, 1.0 / 2.4) - 0.055)


_LINEAR_LEVELS = _decode_srgb(np.arange(256, dtype=np.float64) / 255.0)


class ExposureCorrector:
    """Apply optional automatic exposure, manual EV and display gamma.

    Args:
        mode: ``off`` or ``manual`` uses only explicit EV/gamma settings.
            ``auto`` also estimates a conservative frame exposure adjustment.
        ev: Manual exposure compensation in stops, from -4 to 4. One positive
            stop doubles linear-light values before clipping and encoding.
        gamma: Display gamma from 0.1 to 5. Values above 1 brighten the image
            using ``encoded ** (1 / gamma)`` after exposure compensation.
        strength: From 0 to 1, scales only the automatic EV adjustment.

    Auto mode targets linear luminance 0.18 using a trimmed logarithmic mean.
    Near-black and near-white pixels are excluded from estimation. A half-stop
    dead zone leaves ordinary exposures unchanged; the remaining adjustment
    is limited to two stops before applying strength. Estimates have no state,
    so processing order and frame selection cannot change the result.
    """

    def __init__(self, mode="off", ev=0.0, gamma=1.0, strength=1.0):
        if mode not in ("off", "auto", "manual"):
            raise ValueError("exposure mode must be off, auto or manual")
        self.mode = mode
        self.ev = self._number("ev", ev, -4.0, 4.0)
        self.gamma = self._number("gamma", gamma, 0.1, 5.0)
        self.strength = self._number("strength", strength, 0.0, 1.0)
        self._manual_lut = self._make_lut(self.ev)

    @staticmethod
    def _number(name, value, minimum, maximum):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("{} must be a finite number in [{}, {}]".format(
                name, minimum, maximum)) from None
        if not math.isfinite(number) or not minimum <= number <= maximum:
            raise ValueError("{} must be a finite number in [{}, {}]".format(
                name, minimum, maximum))
        return number

    def _make_lut(self, ev):
        linear = np.clip(_LINEAR_LEVELS * (2.0 ** ev), 0.0, 1.0)
        encoded = np.clip(_encode_srgb(linear), 0.0, 1.0)
        if self.gamma != 1.0:
            encoded = np.power(encoded, 1.0 / self.gamma)
        return np.rint(encoded * 255.0).clip(0, 255).astype(np.uint8)

    @staticmethod
    def _automatic_ev(frame):
        # Bound estimator memory and work, including for very large videos.
        height, width = frame.shape[:2]
        step = max(1, int(math.ceil(math.sqrt(height * width / 65536.0))))
        rgb = _LINEAR_LEVELS[frame[::step, ::step]]
        luminance = (rgb[..., 0] * 0.0722 + rgb[..., 1] * 0.7152
                     + rgb[..., 2] * 0.2126)
        # Leave a tiny margin for the weighted-sum rounding of neutral pixels.
        useful = luminance[(luminance > _LINEAR_LEVELS[4] + 1e-12)
                           & (luminance < _LINEAR_LEVELS[251] - 1e-12)]
        if useful.size == 0:
            return 0.0
        low, high = np.percentile(useful, (5.0, 95.0))
        central = useful[(useful >= low) & (useful <= high)]
        if central.size == 0:
            return 0.0
        average = float(np.exp(np.mean(np.log(central))))
        ev = math.log2(0.18 / average)
        # Subtract the dead zone to keep the transition continuous and gentle.
        if abs(ev) <= 0.5:
            return 0.0
        ev -= math.copysign(0.5, ev)
        return max(-2.0, min(2.0, ev))

    def apply(self, frame):
        """Return a new uint8 BGR array with the input resolution.

        ``frame`` must be a nonempty HxWx3 numpy array with dtype uint8.
        Neither successful correction nor validation modifies the input.
        """
        if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
                or frame.ndim != 3 or frame.shape[2] != 3
                or frame.shape[0] == 0 or frame.shape[1] == 0):
            raise ValueError("frame must be a nonempty uint8 BGR array (H, W, 3)")
        if self.mode != "auto" or self.strength == 0.0:
            return self._manual_lut[frame]
        auto_ev = self._automatic_ev(frame) * self.strength
        if auto_ev == 0.0:
            return self._manual_lut[frame]
        return self._make_lut(self.ev + auto_ev)[frame]
