import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.data import Catalog, Setup  # noqa: E402


def build_setup(model="TEST KV100", motor_id="m1", prop='P 20x6"', synthetic=False, **motor_overrides) -> Setup:
    """Simple setup: thrust 1000..5000 g across 20..100% throttle, power 80..720 W at 48 V."""
    motor = {"motor_id": motor_id, "manufacturer": "Test", "model": model, "kv": 100, "mass_g": 200.0,
             "max_current_a": 40.0, "synthetic": synthetic, "source": "test"}
    motor.update(motor_overrides)
    thr = np.array([20, 40, 60, 80, 100], dtype=float)
    thrust = np.array([1000, 2000, 3000, 4000, 5000], dtype=float)
    power = np.array([80, 200, 350, 520, 720], dtype=float)
    return Setup(setup_id=f"{motor_id}|{prop}|12S", motor=motor, prop=prop, prop_diameter_in=20, prop_pitch_in=6,
                 prop_mass_g=40.0, cells=12,
                 curve={"throttle_pct": thr, "thrust_g": thrust, "power_w": power, "current_a": power / 48,
                        "rpm": thr * 50, "temp_c": np.full(5, 70.0), "voltage_v": np.full(5, 48.0)})


def build_catalog(*setups: Setup) -> Catalog:
    motors = pd.DataFrame([s.motor for s in setups]).drop_duplicates("motor_id")
    return Catalog(motors=motors, points=pd.DataFrame(), setups=list(setups))


def scaled(setup: Setup, factor: float) -> Setup:
    """Same curve with power (and current) multiplied by factor: a less (>1) or more (<1) efficient twin."""
    curve = dict(setup.curve, power_w=setup.curve["power_w"] * factor, current_a=setup.curve["current_a"] * factor)
    return Setup(**{**setup.__dict__, "curve": curve})
