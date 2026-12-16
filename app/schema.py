"""
Selection requirements: every parameter that can influence a motor choice.

A constraint left as None is switched OFF. Field descriptions are shown in the
UI and also handed to the LLM as the tool schema, so keep them precise.
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field

Objective = Literal[
    "weighted",
    "min_hover_current",
    "max_hover_efficiency",
    "min_hover_power",
    "max_flight_time",
    "min_propulsion_mass",
    "max_thrust_to_weight",
    "closest_hover_throttle",
]


class ScoreWeights(BaseModel):
    """Relative importance for objective='weighted'. Each metric is normalized 0..1 across passing candidates."""
    efficiency: float = Field(1.0, ge=0, description="Hover g/W (higher is better)")
    current: float = Field(0.5, ge=0, description="Hover current per motor (lower is better)")
    throttle_fit: float = Field(0.7, ge=0, description="Closeness of hover throttle to the target")
    thrust_to_weight: float = Field(0.3, ge=0, description="Control margin (higher is better, capped at 1.5x min T/W)")
    mass: float = Field(0.5, ge=0, description="Propulsion mass (lower is better)")
    temperature: float = Field(0.2, ge=0, description="Max operating temperature (lower is better)")


class Requirements(BaseModel):
    # --- Airframe ---
    mass_kg: float = Field(10.0, gt=0, description="Vehicle mass in kg")
    mass_mode: Literal["auw", "dry"] = Field(
        "auw", description="'auw' = mass_kg is total take-off weight incl. motors/props; "
                           "'dry' = mass_kg excludes motors, props and ESCs (engine adds them)")
    rotor_count: int = Field(4, ge=1, le=16, description="Number of motors (4 quad, 6 hexa, 8 octo)")
    coaxial: bool = Field(False, description="Rotors are stacked in coaxial pairs (X8, Y6)")
    coaxial_loss: float = Field(0.15, ge=0, le=0.5,
                                description="Thrust lost per motor in a coaxial pair vs. isolated test (0.15 = 15%)")
    esc_mass_g: float = Field(0.0, ge=0, description="ESC mass per motor in g (dry mode only)")
    prop_mass_g: Optional[float] = Field(
        None, gt=0, description="Mass of one prop in g, used only where the test data has none (dry mode)")

    # --- Hover ---
    hover_throttle_target: float = Field(50.0, gt=0, le=100, description="Desired hover throttle %")
    hover_throttle_min: Optional[float] = Field(None, ge=0, le=100, description="Reject if hover throttle % below this")
    hover_throttle_max: Optional[float] = Field(None, ge=0, le=100, description="Reject if hover throttle % above this")
    min_thrust_to_weight: Optional[float] = Field(
        2.0, ge=1, description="Minimum total max thrust / weight (2.0 typical, 1.6 heavy-lift, 3+ agile)")

    # --- Electrical ---
    cells_allowed: Optional[list[int]] = Field(None, description="Allowed battery cell counts, e.g. [12] or [6, 12]")
    max_hover_current_a: Optional[float] = Field(None, gt=0, description="Max hover current per motor, A")
    max_peak_current_a: Optional[float] = Field(None, gt=0, description="Max full-throttle current per motor (ESC rating), A")
    max_total_hover_current_a: Optional[float] = Field(None, gt=0,
                                                       description="Max total hover current from battery, A")
    respect_motor_rating: bool = Field(True, description="Reject setups whose full-throttle current exceeds the motor's rated max")
    min_hover_efficiency_gw: Optional[float] = Field(None, gt=0, description="Minimum hover efficiency, g/W")

    # --- Physical ---
    min_prop_diameter_in: Optional[float] = Field(None, gt=0, description="Smallest allowed prop diameter, inch")
    max_prop_diameter_in: Optional[float] = Field(None, gt=0, description="Largest prop the frame fits, inch")
    max_motor_mass_g: Optional[float] = Field(None, gt=0, description="Max mass of one motor, g")
    max_temp_c: Optional[float] = Field(None, gt=0, description="Max motor operating temperature, °C")

    # --- Environment ---
    altitude_m: float = Field(0.0, ge=-500, le=6000,
                              description="Site elevation above sea level, m (pressure altitude). For a density "
                                          "altitude, set ambient_temp_c to the ISA temperature at that altitude.")
    ambient_temp_c: float = Field(15.0, ge=-40, le=55, description="Actual ambient air temperature, °C")
    bench_ambient_c: float = Field(25.0, ge=-20, le=50,
                                   description="Air temperature during the thrust-stand test, °C (assumed 25 if unknown); "
                                               "hotter air adds the difference to estimated motor temperature")

    # --- Endurance ---
    battery_capacity_mah: Optional[float] = Field(None, gt=0,
                                                  description="Battery capacity, mAh (pack voltage taken from each setup's cell count)")
    battery_chemistry: Literal["lipo", "liion"] = Field("lipo", description="Battery chemistry: lipo or liion "
                                                         "(sets the voltage curve, sag and mass estimate)")
    battery_usable_fraction: float = Field(0.8, gt=0, le=1, description="Usable share of battery capacity")
    avionics_power_w: float = Field(15.0, ge=0, description="Non-propulsion power draw (FC, payload, radios), W")

    # --- Catalog filters ---
    include_synthetic: bool = Field(False, description="Include SYNTHETIC test motors")
    manufacturers: Optional[list[str]] = Field(None, description="Only these manufacturers")

    # --- Ranking ---
    objective: Objective = Field("weighted", description="What 'best' means")
    weights: ScoreWeights = Field(default_factory=ScoreWeights)
    top_n: int = Field(10, ge=1, le=100)
    include_rejected: bool = Field(False, description="Also return rejected setups with reasons")


SweepVariable = Literal["altitude_m", "ambient_temp_c", "mass_kg"]


class SweepSpec(BaseModel):
    """Re-run the evaluation for a range of one input; at most 25 values."""
    variable: SweepVariable = Field(..., description="What to vary: altitude_m, ambient_temp_c or mass_kg")
    start: float = Field(..., description="First value")
    stop: float = Field(..., description="Last value (included)")
    step: float = Field(..., gt=0, description="Step between values")
    metrics: list[str] = Field(default_factory=lambda: ["hover_throttle_pct", "hover_efficiency_gw", "thrust_to_weight"],
                               description="Result columns to show per value")


Intent = Literal["select", "lookup", "compare", "sweep", "max_payload"]


class Question(BaseModel):
    """What the user asked: which calculation to run, on which motors, with which settings."""
    intent: Intent = Field("select", description="select = find motors; lookup = named motors at these conditions; "
                                                 "compare = named motors side by side; sweep = vary one input; "
                                                 "max_payload = heaviest weight each setup can take")
    motors: list[str] = Field(default_factory=list, description="Motor names exactly as the user wrote them")
    sweep: Optional[SweepSpec] = None
    top_n_for_analysis: int = Field(5, ge=1, le=20, description="Shortlist size used when no motors are named")
    requirements: Requirements = Field(default_factory=Requirements)
