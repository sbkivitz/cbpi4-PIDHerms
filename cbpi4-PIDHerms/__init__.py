import asyncio
import logging
from cbpi.api import *
from cbpi.api import clock
from cbpi.api.dataclasses import NotificationType
import math
import re
import time
import datetime

@parameters([Property.Sensor(label = "HLT_Sensor",
                             description="Sensor of HLT Kettle"),
             Property.Number(label="DeltaTemp", configurable=True, default_value=3,
                             description="Width of the HLT overshoot band, in the configured temperature unit. The mash (outer) PID raises the HLT setpoint up to mash_target + DeltaTemp when it wants heat, and eases it back toward mash_target as the mash reaches setpoint, so at rest the HLT sits close to the mash temperature. A HERMS only moves heat while the HLT is hotter than the wort, so this must be greater than 0; values of 0 or less are raised to a small floor. System-dependent (insulation, hose length/run, HERMS coil surface area and efficiency) - tune it to your rig. Lower tracks the mash more tightly and is gentler on enzymes but ramps slower; higher ramps faster but risks denaturing enzymes in the coil."),
             Property.Number(label="MashIn_DeltaTemp", configurable=True,
                             description="Width of the HLT overshoot band while the mash tun holds only water, i.e. during Mash In before the grain goes in. DeltaTemp is a compromise between ramp rate and not cooking enzymes in the coil - but there are no enzymes in the tun yet, so that compromise is being paid for nothing. Measured on a 30 L / 6.5 kW HERMS heating tap water to a 163 F strike: at DeltaTemp 5.4 F the ramp takes 64 min and 13.6 of those are spent on the final 5 F; at 12 F it is 54 min with 5.2 on the final 5 F. Returns flatten past about 18 F because the element saturates. Leave blank to use DeltaTemp and change nothing. The wider band applies only from the start of Mash In until strike temperature is reached, which is exactly the window in which the tun is known to be grain-free."),
             Property.Number(label="MashIn_Pump_Within", configurable=True,
                             description="Mash In only, while the tun holds water and no grain: keep the pump off and heat the HLT alone until it is within this many degrees of the mash target, then ask you to start the wort pump - so hot water runs through the hoses for the end of the heat-up only. The element runs flat out either way, so the heat-up takes about as long. Set it wider than the HLT element's proportional band, about 100 / HLT_P degrees, or the element backs off while it waits. If the HLT stops warming while it waits, you are asked for the pump anyway, with a warning. Leave blank to be asked for the pump from the start. The pump never starts by itself: until you start it, nothing heats the mash through the coil."),
             Property.Number(label="Rest_DeltaTemp", configurable=True,
                             description="With grain in: the most the HLT is held over the mash target once the mash has reached it, in the configured unit. While the mash is still under the target, the HLT may be over it by this plus half of however far under the mash is, up to DeltaTemp, so the HLT comes down as the mash nears the target and its heat can't carry the mash over a rest, or over the next step's target at the end of a ramp. The wort leaving the coil is no hotter than the HLT, so the enzymes see this little too. In a cold room, where that would hold the mash under the target, the HLT is let up, as far as DeltaTemp, until the mash holds within 0.45 F (0.25 C) of the target by its probe, and comes back down as the mash reaches it. Smaller keeps the mash further from going over. Leave blank for 2 F (1.1 C). Set it to DeltaTemp or more for the HLT to run as before."),
             Property.Number(label="P", configurable=True, default_value=2.0,
                             description="P value of the mash (outer) PID, in degrees of HLT offset per degree of mash error. NOTE: these are NOT heater-percent gains and must not be taken from the PID AutoTune plugin - use HLT_P/HLT_I/HLT_D for that."),
             Property.Number(label="I", configurable=True, default_value=0.005,
                             description="I value of the mash (outer) PID (degrees of HLT offset per degree of mash error per second)"),
             Property.Number(label="D", configurable=True, default_value=0.0,
                             description="D value of the mash (outer) PID. 0 is a good starting point - the inner HLT loop already damps the response."),
             Property.Number(label="HLT_P", configurable=True, default_value=117.0795,
                             description="P value of the HLT (inner) PID - holds the HLT at the setpoint the mash loop asks for"),
             Property.Number(label="HLT_I", configurable=True, default_value=0.2747,
                             description="I value of the HLT (inner) PID"),
             Property.Number(label="HLT_D", configurable=True, default_value=41.58,
                             description="D value of the HLT (inner) PID"),
             Property.Select(label="SampleTime", options=[2,5], 
                             description="PID Sample time in seconds. Default: 5 (How often is the output calculation done)"),
             Property.Number(label="Max_Pump_Temp", configurable=True, default_value=88,
                             description="Max temp the pump can work in. The pump stops when the mash reaches this, with a notification. Interpreted in the configured temperature unit; the default is 88 C / 190.4 F."),
             Property.Number(label = "Max_Output", configurable = True, default_value = 100, 
                             description="Max power for PID and Ramp up."),
             Property.Number(label="Max_Boil_Output", configurable=True, default_value=85,
                             description="Power when Max Boil Temperature is reached."),
             Property.Number(label="Max_Boil_Temp", configurable=True, default_value=98,
                             description="When Temperature reaches this, power will be reduced to Max Boil Output. Interpreted in the configured temperature unit; the default is 98 C / 208.4 F."),
             Property.Number(label="Max_PID_Temp", configurable=True,
                             description="When the mash reaches this, the PID stops regulating and the element runs at a fixed Max_Output, with a notification. Interpreted in the configured temperature unit; the default is 88 C / 190.4 F."),
             Property.Number(label="Sensor_Stale_Seconds", configurable=True, default_value=300,
                             description="Seconds a mash or HLT sensor may repeat the exact same numeric value before heating is suspended. Default: 300 seconds."),
             Property.Number(label="Rest_Interval", configurable=True, default_value=600,
                             description="Rest the pump after this many seconds during the mash."),
             Property.Number(label="Rest_Time", configurable=True, default_value=60,
                             description="Rest the pump for this many seconds every rest interval."),
             Property.Select(label="Pump_Rest", options=["Yes", "No"],
                             description="Rest the pump periodically. No runs it continuously - the coil then never sits full of static wort."),
             Property.Kettle(label="HLT_Kettle",
                             description="Optional. The HLT, so its setpoint shows what this cascade is commanding. Found from HLT_Sensor when left blank.")])

class PID_HERMS(CBPiKettleLogic):

    # The inner (HLT) loop must settle faster than the outer (mash) loop or the two
    # hunt against each other. The outer PID runs this many times slower.
    OUTER_LOOP_RATIO = 5
    # SampleTime, the seconds between control decisions: the setting offers 2
    # and 5, and anything from 1 to 60 is used as it is. Faster than once a
    # second is faster than a probe gives a new reading. Slower than once a
    # minute leaves the element as one decision set it for that long, and an
    # infinite one would leave it for good.
    MIN_SAMPLE_TIME = 1.0
    MAX_SAMPLE_TIME = 60.0
    # Consecutive failed HLT reads tolerated before the heater is cut.
    MAX_HLT_READ_FAILURES = 5
    # Fallback if an older core does not tell us a sensor-specific max_age.
    MAX_SENSOR_AGE = 30
    # Exact repeated values are weaker evidence than sensor age because a mash
    # at rest can legitimately sit on one quantised reading for a while. Five
    # minutes is still far longer than the 15s/30s source-age conventions, but
    # bounds a frozen mash probe before an active HERMS can drift badly.
    DEFAULT_SENSOR_STALE_SECONDS = 300
    # What run() takes each setting left empty as (blank_defaults). The
    # temperature limits are Celsius, and DeltaTemp and Rest_DeltaTemp are in
    # Celsius degrees; blank_defaults() gives them in the configured unit. Not
    # here, because an empty one is not a number but a way of working:
    # MashIn_DeltaTemp (it is DeltaTemp), MashIn_Pump_Within (the pump is asked
    # for from the start), and the links HLT_Sensor and HLT_Kettle (found from
    # HLT_Sensor).
    BLANK = {
        "DeltaTemp": 3.0,
        # 2 F, given in Celsius as DeltaTemp is.
        "Rest_DeltaTemp": 10.0 / 9.0,
        "P": 2.0,
        "I": 0.005,
        "D": 0.0,
        "HLT_P": 117.0795,
        "HLT_I": 0.2747,
        "HLT_D": 41.58,
        "SampleTime": 5,
        "Max_Pump_Temp": 88,
        "Max_Output": 100,
        "Max_Boil_Output": 85,
        "Max_Boil_Temp": 98,
        "Max_PID_Temp": 88,
        "Sensor_Stale_Seconds": DEFAULT_SENSOR_STALE_SECONDS,
        "Rest_Interval": 600,
        "Rest_Time": 60,
        "Pump_Rest": "Yes",
    }
    BLANK_TEMPERATURES = ("Max_Pump_Temp", "Max_Boil_Temp", "Max_PID_Temp")
    # DS18B20 12-bit resolution is 0.0625 C, or 0.1125 F. Treat adjacent
    # quantised values as unchanged so a probe flapping one count cannot reset
    # the stale timer forever.
    SENSOR_REPEAT_EPSILON_C = 0.07
    SENSOR_REPEAT_EPSILON_F = 0.12
    # How far below target a reading must sit before a frozen value counts as
    # evidence of a fault rather than evidence of good control. Roughly the
    # band a competent PID holds, so anything inside it is a hold, not a stall.
    SENSOR_SETTLED_BAND_C = 0.5
    SENSOR_SETTLED_BAND_F = 0.9
    # Outer gains are degrees of HLT offset per degree of mash error, so sane values
    # are single digits. Anything this large is almost certainly a heater-percent gain
    # carried over from a pre-0.0.7 config or from AutoTune.
    LEGACY_GAIN_THRESHOLD = 20.0
    # How long the outer loop may sit pinned at the top of the DeltaTemp band, while
    # the mash is still short of target, before we tell the user the band is too narrow
    # for their rig. The required offset depends on insulation, hose run and coil
    # surface area, so it cannot be guessed - but it can be detected.
    SATURATION_WARN_SECONDS = 900

    # Integral state carried across restarts of the same kettle's logic, keyed by
    # kettle id, as {kettle_id: (brewing_time, outer_iTerm, inner_iTerm)}.
    #
    # A step transition tears the logic down and builds it again: MashInStep's
    # on_stop() switches AutoMode off, which cancels this task, and the next
    # step's on_start() switches it back on, which constructs a fresh one. Two
    # consecutive rests on the same kettle at the same target therefore restart
    # the controller for no reason.
    #
    # The integral is what holds the steady-state HLT-over-mash offset - roughly
    # two degrees on a typical rig, purely to cover losses. A new instance starts
    # at zero and has to rebuild it with I=0.005, which takes many minutes, and
    # the mash sags for all of them. On a four-rest profile that is four dips,
    # each at a rest boundary, each costing exactly the enzyme activity the rest
    # exists to produce.
    #
    # Carried rather than persisted: this is live control state, not
    # configuration, and it must not survive a restart of the server where the
    # kettle may have gone cold.
    _carried_integral = {}

    # How long carried integral state stays usable, in brewing seconds. Beyond
    # this the rig has probably been left alone and the thermal situation has
    # changed, so starting clean is safer than resuming a stale bias.
    INTEGRAL_CARRY_MAX_AGE = 300

    # How much the mash must rise, by unit, for the ramp to count as still
    # climbing (_mash_is_climbing), judged on the reading smoothed over
    # CLIMB_SMOOTH_SECONDS. More than two steps of a DS18B20 (0.0625 C, 0.1125
    # F): a probe flickering a step either way is not a climb. The question is
    # whether the ramp is moving at all, not how fast.
    #
    # Together with SATURATION_WARN_SECONDS this sets the slowest rise still
    # counted as progress - 0.25 F in 15 minutes, 1 F an hour. Anything slower
    # is a stall in every sense that matters to a brewer.
    CLIMB_MIN_RISE = {"C": 0.14, "F": 0.25}
    CLIMB_SMOOTH_SECONDS = 60.0

    # How much hotter the HLT must be than the mash before heat is considered to
    # be flowing. Small: the question is the direction of the gradient, not its
    # size. A HERMS with the HLT half a degree above the mash is delivering, just
    # slowly.
    HEAT_FLOW_MARGIN = 0.5

    # While MashIn_Pump_Within holds the pump for the HLT to warm, nothing else
    # watches the HLT: the step's heat-stall watch is told no heat can reach the
    # mash, which with the pump off is true. So this does. Less rise than this,
    # for this long, with the element on, is an HLT that is not heating - the
    # selector left on the boil kettle, a dead element or SSR - and an
    # unattended start would otherwise sit there until somebody came to look.
    MASHIN_WAIT_STALL_SECONDS = 600
    MASHIN_WAIT_MIN_RISE = 0.5

    #: Reported to anything that wants to know whether heat can reach the mash
    #: right now - the step's heat-stall watch in particular. Starts True so a
    #: logic that has not completed a cycle yet is not assumed broken.
    heat_available = True

    #: The narrowest rest band used, whatever Rest_DeltaTemp says: the outer
    #: PID's ceiling has to stay above its floor of 0.
    MIN_REST_BAND = 0.1
    #: How much higher the HLT may be for each degree the mash is still under
    #: its target, over Rest_DeltaTemp (_rest_band). Half a degree, not one:
    #: an HLT left with nearly twice the mash's heat (a step mash's second
    #: rest, its sparge water still in it) and a strong coil, with the mash
    #: probe half a minute behind, otherwise reach the end of a ramp with the
    #: HLT holding enough heat to carry the mash more than 0.5 F past the next
    #: rest once the element is off.
    REST_BAND_PER_DEGREE = 0.5
    #: The least target a step can have and still be the mash-out
    #: (_at_mash_out), by unit. Under it a step is a rest whose enzymes the rest
    #: band protects: an alpha-amylase rest goes to about 162 F (72 C).
    MASH_OUT_FROM = {"C": 74.0, "F": 165.0}
    #: At the mash-out the rest band is off, and the HLT may lead the step's
    #: target by this much, by unit, or by DeltaTemp where that is more. A
    #: mash-out may go up to 2 F over its target - the enzymes are being
    #: stopped, not kept - while every other rest and ramp keeps to 0.5 F. On
    #: the bench's Monte Carlo (the rig's settings, Goldilocks and Test Recipes
    #: v5, v6 and v6c, garages 40-80 F, the probe in the mash or at the HERMS
    #: out, a checked probe or one 0.5 C off; 1600 brews) 8 F kept every brew
    #: within 2 F (at most 1.98 F, with the probe 0.5 C off), and brought the
    #: mash-out's timer in 8 to 25 minutes in the median, not 12 to 33; 10 F
    #: took 7 brews past 2 F.
    MASH_OUT_LEAD = {"C": 4.4, "F": 8.0}
    #: How close under its target the rest band holds the mash, by its probe's
    #: reading, in a cold room (_learn_rest_extra), by unit. This close only
    #: for a mash probe checked against a reference thermometer, its offset
    #: set (the README's tuning, part 3): a DS18B20 may read up to 0.5 C off,
    #: in steps of 0.0625 C, and a probe reading low leaves the real mash that
    #: much warmer than it says. On the bench's Monte Carlo (the probe in the
    #: mash, CraftBeerPi's strike water cut at 0.65), with a probe within 0.1 C
    #: the mash settled about 0.17 F nearer its rests than at 0.45 F, and its
    #: worst over a rest rose from about 0.25 F to 0.45 F, no brew going more
    #: than 0.5 F over that didn't at 0.45 F; with one up to 0.5 C off, 14-21
    #: brews in 100 went more than 0.5 F over, against 4-17 at 0.45 F. Still
    #: inside the step's own "reached" tolerance (CBPiStep.target_reached,
    #: 0.5 F / 0.3 C), so the rest's timer starts, and well inside
    #: SENSOR_SETTLED_BAND (0.9 F / 0.5 C), so the probes' watch takes a mash
    #: held there as held, not stuck.
    REST_HOLD_WITHIN = {"C": 0.15, "F": 0.25}
    #: How fast the rest band's extra moves, in degrees a second for each
    #: degree the mash sits off REST_HOLD_WITHIN under its target, on the
    #: samples where it moves at all. The outer PID answers once in
    #: OUTER_LOOP_RATIO samples, and the extra only rises while that answer is
    #: pinned to the ceiling as it stands now, so in practice it moves about a
    #: fifth of this: a third of a degree a minute for a mash held a degree
    #: under. Not faster: at the start of a step the probe still lags the
    #: dough-in or the climb before, the mash looks settled, and an extra that
    #: rises at the full rate there opens the band and takes the mash over.
    REST_EXTRA_RATE = 1.0 / 40.0
    #: The mash counts as held back, for the extra to rise, once it has not
    #: risen this much, by unit, in REST_SETTLED_SECONDS - a ramp's own climb is
    #: faster - so the extra waits while a ramp is still climbing towards its
    #: target and never winds up on the way, but doesn't wait for a mash
    #: creeping up the last degree.
    REST_SETTLED_RISE = {"C": 0.28, "F": 0.5}
    REST_SETTLED_SECONDS = 60.0
    #: Water only, with the HLT already over the mash target, the mash probe
    #: counts as caught up with the water once it has climbed less than
    #: REST_SETTLED_RISE in this many seconds of brewing time: under 1.5 F
    #: (0.8 C) a minute, about the fastest a HERMS warms a mash tun, so a
    #: faster climb is the probe catching up (_water_led).
    WATER_CAUGHT_UP_SECONDS = 20.0

    def _rest_band(self, band, target_temp, current_temp):
        """With grain in: how far over the mash's target the outer loop may ask
        for the HLT now. Once the mash is at its target, Rest_DeltaTemp, plus
        any extra a cold room has been found to need (_learn_rest_extra);
        while it is still under, that plus REST_BAND_PER_DEGREE (a half) of
        however far under it is; never more than `band` (DeltaTemp).

        A HERMS can heat the mash but never cool it, and the HLT's heat goes on
        reaching the mash for as long as the wort pump runs, whatever the
        element is asked for. Held DeltaTemp over the target as the mash
        arrives, the HLT carries the mash over the rest, or over the next
        step's target at the end of a ramp. An HLT no more over the target than
        half of how far the mash is under it, plus Rest_DeltaTemp, brings the
        two to no more than two-thirds of Rest_DeltaTemp over the target, as
        long as the HLT holds no more than twice the mash's heat per degree
        (a step mash's HLT, its sparge water still in it) - and the rest's
        losses take that. Far from the target it is DeltaTemp, so a ramp is as
        fast as before until its last few degrees; at the target it is the
        little that holds the rest against its losses. The wort coming out of
        the coil is no hotter than the HLT, so the enzymes see that little too.

        None, an unset rest_delta, or a target or reading that isn't a number:
        `band`, as before.
        """
        cap = getattr(self, "rest_delta", None)
        if cap is None:
            return band
        try:
            short = float(target_temp) - float(current_temp)
            cap = float(cap) + float(getattr(self, "_rest_extra", 0.0))
        except (TypeError, ValueError):
            return band
        if not (math.isfinite(short) and math.isfinite(cap)):
            return band
        return max(self.MIN_REST_BAND, min(band, cap + self.REST_BAND_PER_DEGREE * max(0.0, short)))

    #: A step that ends the mash, by its name, where the core can't say (StepController._ends_mash): Mash Out,
    #: Mashout, Mash-Out, End of Mash, as BeerSmith and the core's imports name it.
    MASH_OUT_NAME = re.compile(r"^(?:step \d+ )?(?:mash ?out|end of mash)(?: |$)")

    def _at_mash_out(self, target_temp):
        """Is the step heating this mash tun now its mash-out?

        The running step (CraftBeerPi's StepController, the one ACTIVE) must be on this kettle, its target - the
        kettle's - at least MASH_OUT_FROM, and either named for a mash out (StepController._ends_mash: Mash Out,
        Mashout, End of Mash, as imports name it) or the last step that heats this mash tun, everything after it
        on other kettles (the sparge on the HLT, the boil). A name alone isn't enough: a "Mash Out" at 160 F is a
        rest. Without a running step (AUTO alone), a profile, or on any error, False: the rest band as for any rest.
        """
        try:
            unit = getattr(self, "TEMP_UNIT", "C")
            if float(target_temp) < self.MASH_OUT_FROM.get(unit, self.MASH_OUT_FROM["C"]):
                return False
            stepper = getattr(getattr(self, "cbpi", None), "step", None)
            profile = list(getattr(stepper, "profile", None) or [])

            def kettle_of(step):
                props = getattr(step, "props", None)
                return props.get("Kettle") if props is not None and hasattr(props, "get") else None

            def active(step):
                status = getattr(step, "status", None)
                return getattr(status, "value", status) == "A"

            at = next((i for i, s in enumerate(profile) if active(s) and kettle_of(s) == self.id), None)
            if at is None:
                return False
            step = profile[at]
            ends_mash = getattr(type(stepper), "_ends_mash", None)
            if callable(ends_mash):
                named = bool(ends_mash(step))
            else:
                name = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(getattr(step, "name", "") or ""))
                named = bool(self.MASH_OUT_NAME.match(re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()))
            last = not any(kettle_of(s) == self.id for s in profile[at + 1:])
            return named or last
        except Exception as e:  # noqa: BLE001 - not knowing is a rest
            logging.debug("PIDHerms: could not tell whether this is the mash-out: %s", e)
            return False

    def _mash_out_band(self):
        """How far over the target the HLT may be led at the mash-out: MASH_OUT_LEAD, or DeltaTemp where that is
        more, with no rest band."""
        lead = self.MASH_OUT_LEAD.get(getattr(self, "TEMP_UNIT", "C"), self.MASH_OUT_LEAD["C"])
        return max(float(self.delta), float(lead))

    def _learn_rest_extra(self, target_temp, current_temp, seconds):
        """In a cold room the rest's losses need the HLT further over the target
        than Rest_DeltaTemp, and held at the rest band the mash settles under
        the target: a degree or more under, flat, which the probes' watch would
        take for a stuck probe. So while the rest band is what holds the HLT
        back (the outer loop asking for all of it) and the mash sits more than
        REST_HOLD_WITHIN under its target, the band's extra rises, as far as
        DeltaTemp; with the mash closer than that, or over, it comes back
        down. It settles where the mash holds REST_HOLD_WITHIN under the target:
        the least the room needs, found rather than guessed. Kept for this
        logic's run only: each step learns its own."""
        cap = getattr(self, "rest_delta", None)
        if cap is None:
            return
        try:
            short = float(target_temp) - float(current_temp)
            extra = float(getattr(self, "_rest_extra", 0.0))
            ceiling = float(getattr(self.pid, "_outputMax", self.delta))
            asked = float(getattr(self.pid, "_lastOutput", 0.0))
        except (TypeError, ValueError, AttributeError):
            return
        if not (math.isfinite(short) and math.isfinite(extra)):
            return
        hold = self.REST_HOLD_WITHIN.get(getattr(self, "TEMP_UNIT", "C"), self.REST_HOLD_WITHIN["F"])
        held_back = ceiling < float(self.delta) - 1e-9 and asked >= ceiling - 1e-9
        settled = self._rest_settled(float(current_temp))
        if short > hold and not (held_back and settled):
            return
        extra += self.REST_EXTRA_RATE * (short - hold) * float(seconds)
        self._rest_extra = max(0.0, min(float(self.delta) - float(cap), extra))

    def _rest_settled(self, current_temp, mark_attr="_rest_mark", seconds=None):
        """Has the mash stopped climbing: no rise of REST_SETTLED_RISE in `seconds` (REST_SETTLED_SECONDS) of brewing
        time? A new low moves the mark down but not its time, so a mash sinking under the target counts as settled.
        The mark is kept in `mark_attr`, one for each question asked of it."""
        now = clock.now()
        rise = self.REST_SETTLED_RISE.get(getattr(self, "TEMP_UNIT", "C"), self.REST_SETTLED_RISE["F"])
        mark = getattr(self, mark_attr, None)
        if mark is None or current_temp >= mark[0] + rise:
            setattr(self, mark_attr, (current_temp, now))
            return False
        if current_temp < mark[0]:
            setattr(self, mark_attr, (current_temp, mark[1]))
        return now - mark[1] >= (self.REST_SETTLED_SECONDS if seconds is None else seconds)

    def _water_led(self, current_temp, target_temp):
        """Water only: may the outer loop lead the HLT over the mash target
        yet? False holds the HLT where it was when the tun began to hold only
        water (_water_hold_at).

        Hot strike water moved into the mash tun reaches its probe only with
        the probe's lag: for a minute or more, two with a probe in a
        thermowell, it reads far under the water it sits in. Led by that
        reading, the outer loop heats the HLT well over the water for as long
        as the probe takes to catch up, and winds its integral up on it; by
        the time the probe reads the pre-heat the water is past it, and the HLT
        holds more heat than the strike water was heated to, which carries the
        mash over its first rest once the malt is in. So with the HLT already
        over the mash target - its heat reaches the water through the coil
        without the element - the HLT is only held where it was until the
        probe has caught up (climbing less than REST_SETTLED_RISE in
        WATER_CAUGHT_UP_SECONDS). Then the outer loop takes over from where
        the HLT stands, its integral at the HLT's lead over the target, so it
        neither drops the HLT to the target nor heats it further at once. An
        HLT at or under the target, or one that can't be read, is led at
        once: the element is what heats the water then. Starts afresh each
        time the tun holds only water again."""
        hold = getattr(self, "_water_hold_at", None)
        if hold is False:
            return True
        if hold is None:
            try:
                hlt = float(self.HLT_Temp)
                over = math.isfinite(hlt) and hlt > float(target_temp)
            except (TypeError, ValueError):
                over = False
            self._water_hold_at = hold = hlt if over else False
            self._water_mark = None
            if hold is False:
                return True
            logging.info("PIDHerms: the HLT is held at %.1f %s, over the %.1f %s mash target, until the mash "
                         "probe has caught up with the water", hold, self.TEMP_UNIT, float(target_temp),
                         self.TEMP_UNIT)
        if not self._rest_settled(float(current_temp), "_water_mark", self.WATER_CAUGHT_UP_SECONDS):
            return False
        self._water_hold_at = False
        try:
            hlt = float(self.HLT_Temp)
            self.pid._iTerm = min(float(self.pid._outputMax), max(0.0, hlt - float(target_temp)))
            logging.info("PIDHerms: the mash probe has caught up with the water at %.1f %s; the HLT is led from "
                         "%.1f %s", float(current_temp), self.TEMP_UNIT, hlt, self.TEMP_UNIT)
        except (TypeError, ValueError, AttributeError):
            pass
        return True

    def _clamp_hlt_setpoint(self, hlt_setpoint, target_temp):
        """Cap the HLT demand at the mash target when nothing is flowing.

        pump_control() and temp_control() are independent tasks that never talk
        to each other, so during the pump's rest the outer loop carried on
        asking for mash_target + DeltaTemp. The wort trapped in the coil has no
        flow and a lot of surface area against hot liquor, so it heads for HLT
        temperature - and a slug of overheated wort is pushed into the mash when
        the pump restarts. On a sixty minute rest with the default one-minute
        rest in every ten, that happens five times.

        Clamping to the mash target while nothing is moving means the trapped
        wort tends towards exactly the temperature it is supposed to be. It
        costs a little ramp rate, which is the right trade: there is no benefit
        to superheating static wort, and a brewer who wants a faster ramp should
        shorten the rest rather than cook the coil.

        This is a method rather than two inline lines so that a test can call
        it directly. A test that recomputes `min(setpoint, target)` in its own
        body and asserts on that arithmetic passes whatever production does -
        including deleting the clamp entirely.
        """
        if not self._pump_is_running():
            return min(hlt_setpoint, target_temp)
        return hlt_setpoint

    def _pump_is_running(self):
        """Is wort actually moving through the coil right now?

        A HERMS coil transfers heat only while the mash is being recirculated.
        With no agitator configured the rig is assumed to circulate some other
        way, so the coil always counts as carrying heat.
        """
        # getattr, not direct access: this can be reached before run() has
        # assigned the agitator, and a temperature controller must not fall over
        # because it asked about a pump too early.
        agitator = getattr(self, "agitator", None)
        if not agitator:
            return True
        try:
            pump = self.cbpi.actor.find_by_id(agitator)
            return bool(pump is not None and pump.instance is not None
                        and pump.instance.state)
        except Exception:  # noqa: BLE001
            return True

    def _find_hlt_kettle(self):
        """The kettle whose setpoint should show what this cascade is asking for.

        While a HERMS mash is running, the HLT is not being controlled to its
        own configured target - it is being driven to whatever offset the outer
        loop currently wants. The configured number is stale during a mash and
        means nothing: shown instead, a brewer looking at the HLT would see
        168.8 while the cascade is actually asking for 157.

        Named explicitly by HLT_Kettle when set, otherwise found by matching the
        HLT sensor - the same sensor the inner loop already reads, so a rig
        wired sensibly needs nothing configured.

        The field needs an interface whose PropsEdit.js passes label= to kettle,
        sensor, actor and fermenter fields, not only to text, number and select
        ones. Without that it shows as an unlabelled "Kettle" picker inside the
        Mash Tun's own settings, and the HLT sensor field as just "Sensor".
        """
        kettle_id = self.props.get("HLT_Kettle", None)
        try:
            if kettle_id:
                # Never this kettle, however it was chosen.
                #
                # The sensor fallback below refuses to select the controlled
                # kettle, and this does the same for the explicit picker, which
                # offers every kettle including this one. Choosing the mash tun
                # is an ordinary configuration mistake with an extraordinary
                # consequence: _publish_hlt_setpoint writes the commanded HLT
                # target onto the selected kettle, so the mash setpoint becomes
                # the outer loop's own output and the next iteration reads it
                # back as the rest temperature.
                #
                # Measured progression: 65 -> 68 -> 71 -> 74 -> 77 over four
                # decisions, climbing for as long as it runs. A mash does not
                # recover from that.
                if kettle_id == self.id:
                    self._logger.error(
                        "PIDHerms: HLT_Kettle is this kettle. Ignoring it - "
                        "the mash setpoint would become this loop's own "
                        "output and climb without limit. Select the HLT, or "
                        "leave it empty and set HLT_Sensor."
                    )
                else:
                    return self.cbpi.kettle.find_by_id(kettle_id)
            sensor_id = self.props.get("HLT_Sensor", None)
            if not sensor_id:
                return None
            for item in self.cbpi.kettle.data:
                # Never this kettle: the mash tun's own setpoint is the rest
                # temperature and must keep saying so.
                if item.id != self.id and item.sensor == sensor_id:
                    return item
        except Exception as e:
            self._logger.warning("PIDHerms: could not find the HLT kettle: %s", e)
        return None

    def _sync_selected_hlt_target(self):
        """Track any external change to the HLT kettle's target_temp (for
        example from the faceplate) so the brewer's chosen HLT SV is honoured
        and restored on stop instead of being overwritten."""
        hlt = getattr(self, "_hlt_kettle", None)
        if hlt is None or getattr(hlt, "id", None) == getattr(self, "id", None):
            return
        current = getattr(hlt, "target_temp", None)
        last_pub = getattr(self, "_last_published_hlt_sv", None)
        if last_pub is None:
            if current is not None:
                self._hlt_target_before = current
            return
        try:
            changed = (
                current is None
                or not math.isfinite(float(current))
                or abs(float(current) - float(last_pub)) > 1e-6
            )
        except (TypeError, ValueError):
            changed = True
        if changed:
            self._hlt_target_before = current

    def _selected_hlt_target(self):
        """The HLT's own selected target (HLT SV) as a positive finite float,
        or None when unset or non-positive."""
        self._sync_selected_hlt_target()
        raw = getattr(self, "_hlt_target_before", None)
        if raw is None or str(raw).strip() == "":
            return None
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or value <= 0:
            return None
        return value

    def _stopped_pump_hlt_target(self):
        """What to hold the HLT at while the wort pump is stopped after strike
        water is in.

        Before grain is in (grain_present False, e.g. MashIn right after
        BrewStart NEXT while waiting for the wort pump): hold the HLT at its
        own selected target (BrewStart's strike cut).

        Once grain is present (during MashIn's grain-add hold, after MashIn
        NEXT in Saccharification/rests while waiting for the wort pump, or on
        a mid-rest pump stop): cap the hold at the mash target (target_temp) so
        the HLT is never held hotter than the mash rest, preventing overshoot
        when the pump restarts. Returns None (element off) when no valid
        positive target exists."""
        selected = self._selected_hlt_target()
        if not getattr(self, "grain_present", True):
            return selected
        try:
            mash_target = float(self.get_kettle_target_temp(self.id))
            if not math.isfinite(mash_target) or mash_target <= 0:
                mash_target = None
        except (TypeError, ValueError):
            mash_target = None
        if mash_target is None:
            return None
        if selected is None:
            return mash_target
        return min(selected, mash_target)

    def _water_only_hlt_cap(self, target_temp):
        """While the tun holds only water (grain_present False), if the HLT
        already has a selected target genuinely above MashIn's target (such as
        BrewStart's strike cut, more than 0.5 deg above target), never let
        MashIn_DeltaTemp drive the HLT hotter than that strike cut. When
        BrewStart heated the HLT to MashIn's target (or lower), or no HLT
        target is set, return None so MashIn keeps normal headroom to overcome
        ambient loss and reach target."""
        if getattr(self, "grain_present", True):
            return None
        selected = self._selected_hlt_target()
        if selected is None:
            return None
        try:
            target = float(target_temp)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(target) or selected <= target + 0.5:
            return None
        return selected

    def _pause_mash_sensor_watch(self):
        """Pause the mash sensor's repeated-value watch while no wort flows, so
        restarting the pump after a pause does not count paused seconds as a
        frozen probe."""
        try:
            sensor_id = getattr(getattr(self, "kettle", None), "sensor", None)
            watch = getattr(self, "_sensor_watch", None)
            if sensor_id and isinstance(watch, dict) and sensor_id in watch:
                entry = watch[sensor_id]
                now = clock.now()
                entry["changed_at"] += now - entry.get("seen_at", now)
                entry["seen_at"] = now
        except Exception:  # noqa: BLE001
            pass

    async def _publish_hlt_setpoint(self, value):
        """Show the commanded HLT setpoint in the interface.

        Pushed over the websocket rather than saved. This is a transient
        commanded value, not the brewer's configuration: writing it to disk
        every sample would wear the card for nothing and would quietly overwrite
        the number they actually set. on_stop puts the original back. A value
        that is not a number is not shown: temp_control treats the demand it
        leads to as a fault and publishes the mash target instead.
        """
        if getattr(self, "_hlt_kettle", None) is None:
            return
        # Never write this kettle's own setpoint.
        #
        # _hlt_kettle() refuses to resolve to the controlled kettle, so this
        # should be unreachable - and it is guarded anyway because the failure
        # is a mash setpoint that climbs without limit, driven by this loop's
        # own output. That is worth two lines.
        if getattr(self._hlt_kettle, "id", None) == self.id:
            return
        self._sync_selected_hlt_target()
        rounded = round(float(value), 1)
        if not math.isfinite(rounded):
            return
        if self._hlt_kettle.target_temp == rounded:
            self._last_published_hlt_sv = rounded
            return
        self._hlt_kettle.target_temp = rounded
        self._last_published_hlt_sv = rounded
        try:
            await self.cbpi.kettle.push_udpate()
        except Exception as e:
            self._logger.warning("PIDHerms: could not push the HLT setpoint: %s", e)

    def __init__(self, cbpi, id, props):
        super().__init__(cbpi, id, props)
        self._logger = logging.getLogger(type(self).__name__)
        self.sample_time, self.max_output, self.pid = None, None, None
        self.work_time, self.rest_time, self.max_output_boil = None, None, None
        self.max_boil_temp, self.max_pid_temp, self.max_pump_temp = None, None, None
        self.kettle, self.heater, self.agitator = None, None, None
        self._hlt_kettle = None
        self._hlt_target_before = None
        self._last_published_hlt_sv = None
        self._sensor_watch = {}
        self.sensor_stale_seconds = self.DEFAULT_SENSOR_STALE_SECONDS
        self.pump_rest_enabled = True
        self.mashin_pump_within = None
        self._mashin_pump_started = False
        self._mashin_wait = None
    def _mash_is_climbing(self, current_temp):
        """Has the mash risen measurably since the last confirmed rise?

        Deliberately coarse. The question is whether the ramp is making headway
        at all, not how fast - a rig pinned at the top of its band and still
        climbing is working exactly as intended, however slowly.

        The anchor only moves on a confirmed rise or on a new low, so a ramp
        that gains less than CLIMB_MIN_RISE per sample still registers as
        climbing once enough samples have accumulated, rather than being judged
        sample-to-sample and dismissed.

        Judged on the reading smoothed over CLIMB_SMOOTH_SECONDS, not the
        reading itself: a real probe flickers a step or two either way, and
        each flicker up from a new low would otherwise count as a climb, so a
        mash stopped short never stayed "not climbing" long enough to be said.
        """
        now = clock.now()
        value = float(current_temp)
        kept = getattr(self, "_climb_smooth", None)
        if kept is None:
            smooth = value
        else:
            smooth, then = kept
            smooth += (value - smooth) * min(1.0, max(0.0, now - then) / self.CLIMB_SMOOTH_SECONDS)
        self._climb_smooth = (smooth, now)
        threshold = self.CLIMB_MIN_RISE.get(getattr(self, "TEMP_UNIT", "C"), self.CLIMB_MIN_RISE["F"])
        anchor = getattr(self, "_climb_anchor", None)
        if anchor is None or smooth >= anchor + threshold:
            self._climb_anchor = smooth
            return True
        if smooth < anchor:
            # Going backwards is not climbing, and the new low is the anchor to
            # judge any recovery against.
            self._climb_anchor = smooth
            return False
        return False

    def _restore_integral(self):
        """Pick the integral back up if this kettle was being controlled moments ago.

        See _carried_integral. Silently starts clean if there is nothing recent to
        resume, which is the safe direction: a missing bias costs a slow approach,
        a wrong one costs an overshoot.
        """
        carried = self._carried_integral.get(self.id)
        if not carried:
            return
        when, outer_i, inner_i = carried
        age = clock.now() - when
        if (
            age < 0 or age > self.INTEGRAL_CARRY_MAX_AGE
            or not math.isfinite(float(outer_i))
            or not math.isfinite(float(inner_i))
        ):
            self._carried_integral.pop(self.id, None)
            return
        self.pid._iTerm = outer_i
        self.hlt_pid._iTerm = inner_i
        self._logger.info(
            "PIDHerms: resuming integral state for kettle %s after %.0fs "
            "(outer %.3f, inner %.3f)", self.id, age, outer_i, inner_i,
        )

    def _remember_integral(self):
        """Hand the integral to whatever instance controls this kettle next."""
        try:
            if (
                not math.isfinite(float(self.pid._iTerm))
                or not math.isfinite(float(self.hlt_pid._iTerm))
            ):
                self._carried_integral.pop(self.id, None)
                return
            self._carried_integral[self.id] = (
                clock.now(), self.pid._iTerm, self.hlt_pid._iTerm,
            )
        except Exception as e:
            self._logger.debug("Could not carry integral state: %s", e)

    def _float_prop(self, name, default):
        """Read a numeric property, falling back to default when it is missing,
        blank, unparsable or not a finite number.

        A cleared field in the UI then cannot kill the control loop, and a
        typed "nan" or "inf" cannot reach a PID or a limit: float() accepts
        both, a NaN gain makes the PID's output NaN from its first pass on, and
        an infinite one overflows it. A value that is set but cannot be used is
        reported to the brewer, because the loop runs on the default rather
        than on what was typed.
        """
        value = self.props.get(name, None)
        if value is None or str(value).strip() == "":
            return float(default)
        try:
            parsed = float(value)
        except (TypeError, ValueError, OverflowError):
            parsed = float("nan")
        if not math.isfinite(parsed):
            self._tell_config(
                "{} is set to {!r}, which is not a usable number, so {:g} is "
                "used instead.".format(name, value, float(default))
            )
            return float(default)
        return parsed

    @staticmethod
    def _absolute_in(celsius, unit):
        """A temperature in Celsius, in `unit`: Fahrenheit for anything but "C"."""
        celsius = float(celsius)
        if unit == "C":
            return celsius
        return celsius * 9.0 / 5.0 + 32.0

    @classmethod
    def blank_defaults(cls, unit):
        """What run() uses for each setting left empty, in `unit` ("C" or "F"):
        BLANK, with the temperature limits and DeltaTemp in that unit. run()
        reads the same table, so the two can't drift apart."""
        values = dict(cls.BLANK)
        for label in cls.BLANK_TEMPERATURES:
            values[label] = cls._absolute_in(values[label], unit)
        if unit != "C":
            values["DeltaTemp"] = float(values["DeltaTemp"]) * 9.0 / 5.0
            values["Rest_DeltaTemp"] = float(values["Rest_DeltaTemp"]) * 9.0 / 5.0
        return values

    def _temp_default(self, celsius):
        """Return a temperature default in the configured unit."""
        return self._absolute_in(celsius, getattr(self, "TEMP_UNIT", "C"))

    # Below this, an absolute temperature threshold cannot be a Fahrenheit
    # value a brewer meant. A mash runs near 150 F, so any of these thresholds
    # set lower would stop the pump or bypass the PID during a normal rest.
    # 88 and 98 - the historical Celsius defaults - both land here, and so does
    # a typo like 95.
    IMPLAUSIBLE_F_THRESHOLD = 120.0

    def _temperature_prop(self, name, celsius_default):
        """Read an absolute temperature threshold, guarding against Celsius.

        CraftBeerPi seeds its dialogs from plugin metadata, so a brewer who
        opens the kettle properties on a Fahrenheit rig and saves without
        editing persists Max_Pump_Temp='88' - which was authored as Celsius.

        Treating a value EQUAL to the Celsius default as unset cannot tell a
        stale default from a deliberate entry. Taking every configured value
        literally is worse, because the two errors are not symmetric:

          - reading a deliberate 3 as 5.4 widens a band. Wrong, harmless.
          - reading a persisted 88 as 88 F stops the pump for the whole mash,
            on a HERMS, while the element drives the HLT. Dangerous.

        So absolutes are guarded by PLAUSIBILITY rather than by equality. A
        threshold below IMPLAUSIBLE_F_THRESHOLD cannot be a Fahrenheit value
        anyone intended, whether it came from the Celsius default or a typo -
        so this catches more than an equality test would: a typed 95, too.

        Either way the brewer is TOLD, by notification rather than a log line
        nobody reads: a value is never overridden silently.
        """
        default = self._temp_default(celsius_default)
        value = self.props.get(name, None)
        if value is None or str(value).strip() == "":
            return default
        try:
            parsed = float(value)
        except (TypeError, ValueError, OverflowError):
            parsed = float("nan")
        if not math.isfinite(parsed):
            self._tell_config(
                "{} is set to {!r}, which is not a usable number, so {:.1f} {} "
                "is used instead.".format(
                    name, value, default, getattr(self, "TEMP_UNIT", "")
                )
            )
            return default

        unit = getattr(self, "TEMP_UNIT", "C")
        if unit != "C" and parsed < self.IMPLAUSIBLE_F_THRESHOLD:
            converted = parsed * 9.0 / 5.0 + 32.0
            self._tell_config(
                "{} is set to {:g}, which is below any usable mash "
                "temperature in {}. Reading it as {:g} C and using {:.1f} {}. "
                "If you really meant {:g} {}, the pump or the PID would cut "
                "out during a normal rest.".format(
                    name, parsed, unit, parsed, converted, unit, parsed, unit
                )
            )
            return converted
        return parsed

    def _tell_config(self, message):
        """Say something about configuration, once, where the brewer will see it."""
        self._logger.warning("PIDHerms: %s", message)
        try:
            self.cbpi.notify(
                "{} configuration".format(getattr(self.kettle, "name", "Mash")),
                message,
                NotificationType.WARNING,
            )
        except Exception:  # noqa: BLE001 - never let a notice break a start
            pass

    # How far below a limit the mash must fall before reaching it again is
    # announced again, so a reading hovering on the line announces once.
    LIMIT_REARM_MARGIN = 1.0

    def _limit_alert(self, key, reading, limit, describe):
        """Tell the brewer, once, when a limit takes over from the controller.

        Past Max_PID_Temp (or Max_Boil_Temp) the element runs at a fixed power
        with nothing regulating it; past Max_Pump_Temp the pump stops and the
        coil carries no heat. Neither should happen silently.

        A start-up check that compares the two settings would fire at every
        start on the stock defaults, which are equal, about a state a HERMS
        mash never reaches - and stay quiet at settings that still reach it.
        Announcing a limit when it engages is right at both ends: never on a
        normal mash, always when it happens, whatever the settings. On a mash
        that cannot be near 190 F, it is also how a lying probe gets noticed.

        Re-arms once the mash falls LIMIT_REARM_MARGIN below the limit. Never
        raises: an alert must not be the reason control stops.
        """
        try:
            reading = float(reading)
            limit = float(limit)
        except (TypeError, ValueError):
            return
        if not (math.isfinite(reading) and math.isfinite(limit)):
            return
        announced = getattr(self, "_limits_announced", None)
        if announced is None:
            announced = self._limits_announced = set()
        if reading < limit:
            if reading < limit - self.LIMIT_REARM_MARGIN:
                announced.discard(key)
            return
        if key in announced:
            return
        announced.add(key)
        try:
            message = describe()
            getattr(self, "_logger", logging.getLogger(type(self).__name__)).warning(
                "PIDHerms: %s", message
            )
            self.cbpi.notify("PIDHerms", message, NotificationType.WARNING)
        except Exception:  # noqa: BLE001 - never let an alert stop control
            pass

    def _fixed_power_alert(self, current_temp):
        """Announce the element leaving temperature control for a fixed power."""
        try:
            resume = min(float(self.max_pid_temp), float(self.max_boil_temp))
        except (TypeError, ValueError):
            return

        def describe():
            unit = getattr(self, "TEMP_UNIT", "")
            if current_temp >= self.max_boil_temp:
                name, limit, power = (
                    "Max_Boil_Temp", self.max_boil_temp, self.max_output_boil
                )
            else:
                name, limit, power = (
                    "Max_PID_Temp", self.max_pid_temp, self.max_output
                )
            return (
                "Mash is at {:.1f} {u}, at or above {} ({:g} {u}): the element "
                "is running at a fixed {:g}% with no temperature control, and "
                "nothing limits the HLT temperature. Control resumes below "
                "{:g} {u}. If the mash is not really that hot, check its probe."
                .format(float(current_temp), name, float(limit), float(power),
                        resume, u=unit)
            )

        self._limit_alert("fixed_power", current_temp, resume, describe)

    def _pump_limit_alert(self, reading):
        """Announce the pump stopping because the mash reached Max_Pump_Temp."""

        def describe():
            unit = getattr(self, "TEMP_UNIT", "")
            limit = float(self.max_pump_temp)
            return (
                "Mash is at {:.1f} {u}, at or above Max_Pump_Temp ({:g} {u}): "
                "the pump is stopped, so no heat moves through the coil. It "
                "restarts below {:g} {u}. If the mash is not really that hot, "
                "check its probe.".format(float(reading), limit, limit, u=unit)
            )

        self._limit_alert("pump", reading, self.max_pump_temp, describe)

    def _delta_prop(self):
        """Read DeltaTemp, taking the configured value literally.

        This is the case an equality heuristic gets wrong. DeltaTemp is the
        HLT overshoot band, and **3 F is a perfectly sensible band** - tighter
        mash tracking, gentler on the enzymes in the coil. Converting a 3 typed
        on a Fahrenheit rig would silently give 5.4, nearly double what was
        asked for, with no way to express 3 short of typing 3.000001.

        The conversion is still the right DEFAULT, because an untouched field
        really does hold the authored Celsius 3. So: blank takes the unit-aware
        default, anything configured is used as written, and an ambiguous value
        tells the brewer rather than overriding them.
        """
        default = self.blank_defaults(getattr(self, "TEMP_UNIT", "C"))["DeltaTemp"]
        value = self.props.get("DeltaTemp", None)
        if value is None or str(value).strip() == "":
            return default
        try:
            parsed = float(value)
        except (TypeError, ValueError, OverflowError):
            parsed = float("nan")
        if not math.isfinite(parsed):
            self._tell_config(
                "DeltaTemp is set to {!r}, which is not a usable number, so "
                "{:.1f} {} is used instead.".format(
                    value, default, getattr(self, "TEMP_UNIT", "")
                )
            )
            return default
        if (getattr(self, "TEMP_UNIT", "C") != "C"
                and abs(parsed - float(self.BLANK["DeltaTemp"])) < 1e-9):
            # Reported, not overridden. Unlike the absolute thresholds, both
            # readings of this one are safe - a 3 degree band tracks tighter
            # and ramps slower, a 5.4 degree band the reverse - so the brewer's
            # number is honoured and the ambiguity is handed to them.
            self._tell_config(
                "DeltaTemp is set to {:g}, which is also the old Celsius "
                "default. It is being used as {:g} {} exactly as configured; "
                "a {:g} degree HLT band is a reasonable thing to want. If you "
                "meant the Celsius default, enter {:.1f}.".format(
                    parsed, parsed, getattr(self, "TEMP_UNIT", ""),
                    parsed, default,
                )
            )
        return parsed

    @staticmethod
    def _stale_message(label, value, unchanged_for, stale_seconds):
        return (
            "{} sensor has been unchanged at {:.2f} for {:.0f}s "
            "(limit {:.0f}s)"
        ).format(label, value, unchanged_for, stale_seconds)

    def _should_be_changing(self, value, target):
        """Is this reading expected to be moving right now?

        True when it sits far enough below target that heat should be driving it
        up, so a frozen value is genuinely anomalous. False once it reaches the
        target band, where a steady reading is what good control looks like.

        Also False above target: a mash tun has no cooling, so a flat reading
        there is equally expected.

        An unknown target means there is nothing to reason from, so the caller
        keeps the stricter behaviour and the watch still applies.
        """
        if target is None:
            return True
        try:
            target = float(target)
        except (TypeError, ValueError):
            return True
        if not math.isfinite(target):
            return True
        band = (
            self.SENSOR_SETTLED_BAND_C
            if getattr(self, "TEMP_UNIT", "C") == "C"
            else self.SENSOR_SETTLED_BAND_F
        )
        return (target - value) > band

    def _read_trusted_temp(self, sensor_id, label, target=None, heat_path_open=True):
        """Return (temperature, reason) where reason explains why it is unsafe.

        A numeric value alone is not enough: some sensor drivers keep publishing
        their last value after a failed read. Core exposes `age` for drivers that
        can say when they last changed, and the repeated-value watch here covers
        drivers that keep resetting that age around a frozen number.

        `target` is what this sensor is being driven towards, and it decides
        whether a motionless reading is suspicious - see _should_be_changing.

        `heat_path_open` says whether heat can physically reach this vessel right
        now. The mash tun has no element: the coil is its only heat path, and it
        carries nothing while the pump is stopped. A flat mash reading with the
        pump off is the expected physics, not a broken probe, so the caller
        passes the pump state and the watch stands down. The HLT has its own
        element and passes True - a frozen HLT probe while the element is live is
        exactly the case worth catching, and this must not weaken it.
        """
        if not sensor_id:
            return None, "{} sensor is not configured".format(label)

        try:
            state = self.get_sensor_value(sensor_id)
            value = float(state.get("value"))
        except (AttributeError, TypeError, ValueError):
            return None, "No {} sensor reading".format(label)
        if not math.isfinite(value):
            return None, "{} sensor reading is not finite".format(label)

        age = state.get("age")
        if age is not None:
            try:
                age = float(age)
                if not math.isfinite(age):
                    age = None
            except (TypeError, ValueError):
                age = None
        max_age = state.get("max_age")
        if max_age is not None:
            try:
                max_age = float(max_age)
                if not math.isfinite(max_age):
                    max_age = None
            except (TypeError, ValueError):
                max_age = None
        if not max_age or max_age <= 0:
            max_age = self.MAX_SENSOR_AGE
        if age is not None and age > max_age:
            return None, "{} sensor last updated {:.0f}s ago (limit {:.0f}s)".format(
                label, age, max_age
            )
        if age is None:
            return value, None

        try:
            if not isinstance(getattr(self, "_sensor_watch", None), dict):
                self._sensor_watch = {}
            stale_seconds = float(getattr(
                self, "sensor_stale_seconds", self.DEFAULT_SENSOR_STALE_SECONDS
            ))
            if stale_seconds <= 0:
                stale_seconds = self.DEFAULT_SENSOR_STALE_SECONDS

            # Brewing time, not wall-clock, and deliberately different from the
            # age check above.
            #
            # Those two ask different questions. Age asks "did the driver update
            # recently", which is a property of real hardware and belongs on the
            # real clock. This asks "has the temperature failed to move over a
            # span of brewing that matters", which is a property of the process
            # and belongs on the same clock the rest of this loop runs on.
            #
            # Using time.time() here made this the only check in the plugin that
            # ignores the simulator. At 60x, 300 wall-clock seconds is five hours
            # of brewing, so no simulated run could ever reach the limit and no
            # simulated run could ever test it - which is exactly how a false
            # trip reached a live rig. clock.scale() is 1.0 on hardware, so this
            # is bit-identical there.
            now = clock.now()
            key = sensor_id
            watched = self._sensor_watch.get(key)
            epsilon = (
                self.SENSOR_REPEAT_EPSILON_C
                if getattr(self, "TEMP_UNIT", "C") == "C"
                else self.SENSOR_REPEAT_EPSILON_F
            )
            watched_value = None if watched is None else float(watched["value"])
            if (
                watched is None
                or not math.isfinite(watched_value)
                or abs(watched_value - value) > epsilon
            ):
                self._sensor_watch[key] = {
                    "value": value, "changed_at": now, "seen_at": now
                }
                return value, None

            # A reading that does not move is only evidence of a fault when the
            # temperature ought to be moving. Hold a mash on setpoint and a good
            # controller produces precisely this: one quantised value, unchanged,
            # for the length of the rest. Tripping on that turns the heater off
            # *because* the PID is doing its job - and with a DS18B20's 0.0625 C
            # step, and an epsilon that deliberately treats adjacent counts as
            # unchanged, it is the normal case rather than an edge case.
            #
            # A mash held at 152.60 F would trip such a watch after 301s and
            # switch the heater off mid-rest. Left alone it sawtooths for
            # the whole rest - off, sag, "readings restored", on, settle, off -
            # across the phase where stable temperature decides fermentability.
            #
            # So the window only accrues while the reading sits far enough below
            # target to be expected to climb.
            #
            # Once raised, a repeated-value fault is cleared ONLY by the
            # measurement moving - which is the branch above, and the only
            # branch that replaces this entry.
            #
            # Nothing else counts as recovery, and a change of target least of
            # all. The fault handler publishes the HLT target down to the mash
            # target when it cuts heat; without this latch the next iteration
            # would judge the still-frozen reading against that LOWERED target,
            # find it at or above, reset the window, announce "Temperature
            # readings restored" and resume heating. Against the real cascade
            # with a frozen HLT that is OFF at 305s, ON at 310s, OFF at 615s,
            # ON at 620s, with neither reading ever changing - the sawtooth
            # this watch exists to stop, by a different door, and an interface
            # asserting a recovery that has not happened.
            if watched.get("faulted"):
                return None, self._stale_message(
                    label, value, now - watched["changed_at"], stale_seconds
                )

            # A reading that does not move is only evidence of a fault when the
            # temperature ought to be moving. Hold a mash on setpoint and a good
            # controller produces precisely this: one quantised value, unchanged,
            # for the length of the rest. Tripping on that turns the heater off
            # *because* the PID is doing its job - and with a DS18B20's 0.0625 C
            # step, and an epsilon that deliberately treats adjacent counts as
            # unchanged, it is the normal case rather than an edge case.
            #
            # A mash held at 152.60 F would trip such a watch after 301s and
            # switch the heater off mid-rest. Left alone it sawtooths for
            # the whole rest - off, sag, "readings restored", on, settle, off -
            # across the phase where stable temperature decides fermentability.
            #
            # So the window only accrues while the reading sits far enough below
            # target to be expected to climb.
            #
            # This narrowing has a real cost: a probe frozen *at* setpoint is
            # not detected here, and nothing else detects it either.
            #
            # The age check above does not cover it. Age measures republishing,
            # not measurement: a driver that keeps publishing a stale value
            # keeps last_update fresh, so its age never grows. And the tolerance
            # is not 30s - SensorController.expected_max_age() returns
            # max(30, Interval * 3), which is 180s for a OneWire probe at its
            # default Interval of 60. Age catches a driver that stops; it cannot
            # catch one that lies.
            #
            # Do not read a bound into this. The outer loop clamps the
            # *requested* HLT setpoint to target + DeltaTemp; it does not bound
            # the HLT's actual temperature. Given healthy HLT measurement and
            # actuation, a frozen-at-setpoint mash probe drifts the mash towards
            # target + DeltaTemp, which is enough to wreck a rest profile.
            # Thermal overshoot, a hot starting state, or a fault in the HLT's
            # own probe or actuator all void that, and nothing in this function
            # would notice - it sees one sensor at a time.
            # Detecting it needs independent evidence, which this function does
            # not have.
            if not heat_path_open:
                # The dough-in window makes this reachable, not some exotic
                # fault.
                #
                # MashInStep stops the pump the moment strike temperature is
                # reached - deliberately, so grain goes into a still tun - and
                # then waits for a human. With the coil carrying nothing the
                # mash drifts, slowly, towards room temperature: 112.04 ->
                # 111.20 F over eight minutes on the e2e rig. That is under the
                # 0.12 F epsilon per 300 s window, so the watch would read a
                # vessel it had itself been told to isolate as a frozen probe,
                # and log "Mash sensor has been unchanged at 112.04 for 301s -
                # heater turned off" again and again while the brewer is
                # doughing in.
                #
                # The epsilon is what makes a drift indistinguishable from a
                # freeze: anything moving slower than 1.44 F/hour looks
                # identical to a dead probe. Rather than chase a smarter
                # threshold, stand the watch down when the physics says the
                # reading has no reason to move.
                #
                # The window is PAUSED, not reset. Resetting looks equivalent
                # and quietly deletes the watch on some configurations: with
                # Pump_Rest enabled and a Rest_Interval shorter than the window,
                # no continuous pumping stretch is ever long enough to complete
                # one, so a genuinely dead probe would never be caught on a rig
                # that rests its pump often. Carrying changed_at forward by the
                # elapsed interval makes the window count pumping seconds only -
                # it freezes through a rest or a dough-in and resumes where it
                # left off, so the watch survives any rest schedule.
                watched["changed_at"] += now - watched.get("seen_at", now)
                watched["seen_at"] = now
                return value, None

            watched["seen_at"] = now
            if not self._should_be_changing(value, target):
                self._sensor_watch[key] = {
                    "value": value, "changed_at": now, "seen_at": now
                }
                return value, None

            unchanged_for = now - watched["changed_at"]
            if unchanged_for > stale_seconds:
                # Latched on the stored entry, not a replacement, so it
                # survives until the measurement moves.
                watched["faulted"] = True
                return None, self._stale_message(
                    label, value, unchanged_for, stale_seconds
                )
        except Exception as e:  # noqa: BLE001
            getattr(self, "_logger", logging.getLogger(type(self).__name__)).error(
                "PIDHerms: cannot validate %s sensor freshness: %s", label, e
            )
            return None, "{} sensor freshness could not be validated".format(label)
        return value, None

    async def on_stop(self):
        await self.actor_off(self.agitator)
        # Give the HLT its own setpoint back. While the cascade was running its
        # displayed target was whatever the outer loop was commanding; leaving
        # that behind would silently replace the number the brewer configured.
        if getattr(self, "_last_published_hlt_sv", None) is not None:
            self._sync_selected_hlt_target()
        if getattr(self, "_hlt_kettle", None) is not None and \
                getattr(self, "_hlt_target_before", None) is not None:
            self._hlt_kettle.target_temp = self._hlt_target_before
            try:
                await self.cbpi.kettle.push_udpate()
            except Exception as e:
                self._logger.warning(
                    "PIDHerms: could not restore the HLT setpoint: %s", e
                )
        self._hlt_kettle = None
        self._hlt_target_before = None
        self._last_published_hlt_sv = None
    
    def _pump_core_can_say(self):
        """Whether the core keeps the brewer's pump starts (StepController.may_start_pump). On an older core the pump
        runs as it always did."""
        stepper = getattr(self.cbpi, "step", None)
        return bool(getattr(self, "agitator", None)) and asyncio.iscoroutinefunction(
            getattr(stepper, "may_start_pump", None)) and callable(getattr(stepper, "pump_started", None))

    def _pump_started_by_brewer(self):
        """Whether the brewer's start of the wort pump stands (StepController.pump_started): he started it - its own
        press, or Start pump - and hasn't stopped it, or it is running. True on a core that can't say."""
        if not self._pump_core_can_say():
            return True
        try:
            return self.cbpi.step.pump_started(self.agitator) is True
        except Exception as e:  # noqa: BLE001 - not knowing is no permission
            logging.warning("PIDHerms: could not tell whether the wort pump was started, so it waits: %s", e)
            return False

    async def _may_run_pump(self):
        """Whether this logic may switch the wort pump on now. The pump never starts by itself: until the brewer has
        started it, the core asks him for it, once a step - "Start the wort pump to recirculate.", with Start pump -
        and this says no. He stopped it himself during the step: not asked again, the step's line says it's off.
        True on a core that can't say."""
        if not self._pump_core_can_say():
            return True
        try:
            return await self.cbpi.step.may_start_pump(self.agitator, purpose="recirculate", quiet=True) is True
        except Exception as e:  # noqa: BLE001 - not knowing is no permission
            logging.warning("PIDHerms: could not ask for the wort pump, so it waits: %s", e)
            return False

    async def _wait_for_pump_start(self):
        """The wort pump's loop while it waits for the brewer to start the pump: the element held off by temp_control
        (no heat goes through the coil without flow), once said in the log."""
        if not getattr(self, "_waiting_for_pump", False):
            logging.info("PIDHerms: waiting for the brewer to start the wort pump; nothing heats the mash through "
                         "the coil until he does")
        self._waiting_for_pump = True
        await clock.sleep(1)

    def _strike_water_in(self):
        """Whether the strike water is in the mash tun for this brew, as the brewer has said
        (StepController.strike_move_confirmed: his NEXT or answer out of the step holding the water, his START of a
        mash tun step, his own press of the wort pump or of this AUTO, or Water's in). Until he has, this logic runs
        neither the wort pump nor the HLT element: nothing is pumped into an empty mash tun, and nothing heats it
        through the coil. True on a core that can't say, and unless the core says no."""
        said = getattr(getattr(self.cbpi, "step", None), "strike_move_confirmed", None)
        if not callable(said):
            return True
        try:
            return said() is not False
        except Exception as e:  # noqa: BLE001 - not knowing is no permission
            logging.warning("PIDHerms: could not tell whether the strike water is in the mash tun, so the "
                            "wort pump and the coil wait: %s", e)
            return False

    async def _wait_for_strike_water(self):
        """The wort pump's loop, while the strike water isn't in the mash tun: the pump off, once, and the brewer
        told how to go on ("Wort pump held", with Water's in, from the core)."""
        if not getattr(self, "_strike_waiting", False):
            self._strike_waiting = True
            logging.warning("PIDHerms: the strike water isn't in the mash tun yet, so the wort pump stays off "
                            "and nothing heats the mash through the coil")
            try:
                pump = self.cbpi.actor.find_by_id(self.agitator) if self.agitator else None
                if pump is not None and getattr(pump.instance, "state", False):
                    await self.actor_off(self.agitator)
            except Exception as e:  # noqa: BLE001
                self._logger.error("PIDHerms: could not switch the wort pump off: %s", e)
            refuses = getattr(getattr(self.cbpi, "step", None), "strike_move_refuses", None)
            if self.agitator and asyncio.iscoroutinefunction(refuses):
                try:
                    await refuses(self.agitator, logic_kettle=self.id)
                except Exception as e:  # noqa: BLE001 - telling never stops the wait
                    logging.warning("PIDHerms: could not tell the brewer the wort pump waits: %s", e)
        await clock.sleep(1)

    def _mashin_pump_waiting(self):
        """Mash-in, water only: is the pump waiting for the HLT to near the target?

        With MashIn_Pump_Within set, the pump stays off while the tun holds only
        water and the HLT is still more than that far below the mash target, so
        hot water runs through the hoses for the end of the heat-up only. The
        element runs flat out meanwhile - the HLT setpoint is clamped to the
        mash target while nothing flows, and the wait ends before the HLT gets
        close enough for the element to back off.

        Once the pump has started it runs until the grain goes in, however far
        the cold water from the tun pulls the HLT back down: a pump that
        stopped again would only take turns with the element.

        Never waits on what it cannot read. No target, or no fresh HLT reading,
        means circulate as before.
        """
        within = getattr(self, "mashin_pump_within", None)
        if not within:
            return False
        if getattr(self, "grain_present", True):
            # Grain in, or not mashing in at all: the next mash-in waits afresh.
            self._mashin_pump_started = False
            self._mashin_wait = None
            return False
        if getattr(self, "_mashin_pump_started", False):
            return False
        try:
            target = float(self.get_kettle_target_temp(self.id))
            reading = self.get_sensor_value(self.sensor)
            hlt = float(reading.get("value"))
            age, max_age = reading.get("age"), reading.get("max_age")
            if age is not None and max_age is not None and float(age) > float(max_age):
                raise ValueError("stale HLT reading")
        except Exception:  # noqa: BLE001 - unreadable: circulate, as before
            return self._start_mashin_pump(None, None, "unreadable")
        if not (math.isfinite(target) and math.isfinite(hlt)):
            return self._start_mashin_pump(None, None, "unreadable")
        if hlt >= target - within:
            return self._start_mashin_pump(hlt, target, "near")
        now = clock.now()
        wait = getattr(self, "_mashin_wait", None)
        if wait is None:
            self._mashin_wait = {"anchor": hlt, "since": now}
            self._announce_mashin_wait(hlt, target)
            return True
        if hlt >= wait["anchor"] + self.MASHIN_WAIT_MIN_RISE:
            wait["anchor"], wait["since"] = hlt, now
        elif now - wait["since"] >= self.MASHIN_WAIT_STALL_SECONDS:
            on, power, known = self._heater_now()
            try:
                driven = known and on and (power is None or float(power) >= 50)
            except (TypeError, ValueError):
                driven = known and on
            return self._start_mashin_pump(hlt, target, "stalled" if driven else "settled")
        return True

    def _start_mashin_pump(self, hlt, target, why):
        """End the mash-in wait: from here the pump is wanted until the grain goes in. It starts once the brewer
        starts it (pump_control asks him)."""
        self._mashin_pump_started = True
        self._mashin_wait = None
        unit = getattr(self, "TEMP_UNIT", "C")
        if why == "near":
            message = ("HLT at {:.1f} {u}, within {:g} {u} of the {:.1f} {u} mash "
                       "target: time to start the wort pump.").format(
                           hlt, self.mashin_pump_within, target, u=unit)
            kind = NotificationType.INFO
        elif why == "stalled":
            message = ("The HLT has not warmed in {} minutes with its element on - it "
                       "is at {:.1f} {u}. Check the selector, the element and its SSR. "
                       "The wort pump is wanted now, so the mash-in carries on as it "
                       "would have.").format(int(self.MASHIN_WAIT_STALL_SECONDS // 60), hlt, u=unit)
            kind = NotificationType.WARNING
        elif why == "settled":
            message = ("HLT holding at {:.1f} {u}, short of the {:.1f} {u} it waits "
                       "for: time to start the wort pump.").format(
                           hlt, target - self.mashin_pump_within, u=unit)
            kind = NotificationType.INFO
        else:
            logging.warning("PIDHerms: MashIn_Pump_Within cannot read the HLT or the "
                            "mash target - the wort pump is wanted from now, as before")
            return False
        logging.log(logging.WARNING if kind == NotificationType.WARNING else logging.INFO,
                    "PIDHerms: %s", message)
        try:
            self.cbpi.notify("PIDHerms", message, kind)
        except Exception:  # noqa: BLE001 - a notification must not stop the pump
            pass
        return False

    def _announce_mashin_wait(self, hlt, target):
        unit = getattr(self, "TEMP_UNIT", "C")
        message = ("Mash In: heating the HLT first. You'll be asked to start the wort "
                   "pump when the HLT reaches {:.1f} {u}, {:g} {u} below the {:.1f} {u} "
                   "mash target; it is at {:.1f} {u}.").format(
                       target - self.mashin_pump_within, self.mashin_pump_within,
                       target, hlt, u=unit)
        logging.info("PIDHerms: %s", message)
        try:
            self.cbpi.notify("PIDHerms", message, NotificationType.INFO)
        except Exception:  # noqa: BLE001
            pass

    # subroutine that controlls pump aue and ump stop if max pump temp is reached
    async def _pump_wait(self, seconds, sensor_check=False):
        """Wait, but stay responsive to a hold or a stop.

        A work interval that only tests the temperature, or a rest that is a
        single clock.sleep of the whole rest time, looks at neither pump_hold
        nor self.running, so a hold raised one second into a 600 second
        interval would leave the pump recirculating for the remaining 599.

        That defeats the entire point of the hold. Mash-in raises it the moment
        strike is reached so the grain goes into a still tun and so the ramp
        does not overshoot - measured on this plant at +3.0 F with the pump
        running against -0.1 F with it stopped. Ten minutes late is the same as
        never.

        Returns the reason it stopped waiting, so the caller can tell a
        completed interval from an interruption.

        Given nothing to wait - a rest of 0 - it still yields once, so
        pump_control, which goes round on these waits, can never go round
        without letting the rest of CraftBeerPi run: temperature control, a
        Stop, every other kettle.
        """
        deadline = clock.now() + max(0.0, float(seconds))
        if clock.now() >= deadline:
            await clock.sleep(0)
            return "elapsed"
        while clock.now() < deadline:
            if not self.running:
                return "stopped"
            if getattr(self, "pump_hold", False):
                return "hold"
            # A mash-in that starts while the pump is mid-interval waits too.
            if self._mashin_pump_waiting():
                return "hold"
            # The brewer stopped the pump, or it was stopped for safety: it waits for him to start it again. A
            # second first, so pump_control, which asks again at once, never goes round without letting the rest
            # of CraftBeerPi run.
            if not self._pump_started_by_brewer():
                await clock.sleep(1)
                return "brewer"
            if sensor_check:
                try:
                    reading = self.get_sensor_value(self.kettle.sensor).get("value")
                    if reading is not None and reading >= self.max_pump_temp:
                        return "max_temp"
                except Exception:  # noqa: BLE001 - a missing reading is not fatal here
                    pass
            await clock.sleep(1)
        return "elapsed"

    async def pump_control(self):
        #get pump based on agitator id
        self.pump = self.cbpi.actor.find_by_id(self.agitator)

        while self.running:
            # Nothing pumped into the mash tun before the brewer has said its strike water is in it.
            if not self._strike_water_in():
                self._waiting_for_pump = False
                await self._wait_for_strike_water()
                continue
            if getattr(self, "_strike_waiting", False):
                self._strike_waiting = False
                logging.info("PIDHerms: the strike water is in the mash tun - circulating")
            # A step can ask for no flow at all.
            #
            # Mash-in does, the moment strike temperature is reached: grain
            # should go into a still tun, not be pulled into a coil that has no
            # grain bed in front of it yet. It is also what makes a flat-out
            # mash-in ramp safe. The coil is the only path from the HLT to the
            # mash, so stopping the pump cuts that path immediately - measured
            # on this plant, a full-authority ramp overshoots strike by 3.0 F
            # with the pump running and by -0.1 F with it stopped. An element
            # cannot do that, because an element coasts.
            if getattr(self, "pump_hold", False):
                self._waiting_for_pump = False
                try:
                    if (self.pump is not None and self.pump.instance
                            and self.pump.instance.state):
                        await self.actor_off(self.agitator)
                except Exception as e:  # noqa: BLE001
                    self._logger.error("pump hold could not stop the pump: %s", e)
                await clock.sleep(1)
                continue
            # Mash-in with MashIn_Pump_Within set: heat the HLT alone until it
            # nears the mash target, then circulate. Off the same way as a hold.
            if self._mashin_pump_waiting():
                self._waiting_for_pump = False
                try:
                    if (self.pump is not None and self.pump.instance
                            and self.pump.instance.state):
                        await self.actor_off(self.agitator)
                except Exception as e:  # noqa: BLE001
                    self._logger.error("mash-in wait could not stop the pump: %s", e)
                await clock.sleep(1)
                continue
            # get current pump status
            if self.pump.instance:
                pump_on = self.pump.instance.state
            else:
                pump_on = False
            # if the current temp is below the max pump temp, check if pause time is reached to pause pump
            reading = self.get_sensor_value(self.kettle.sensor).get("value")
            self._pump_limit_alert(reading)
            if reading < self.max_pump_temp:
                self._logger.debug("starting pump")
                # Checked immediately before starting, not only at the top of
                # the outer loop: a hold raised while the previous interval was
                # running would otherwise start the pump one more time before
                # anything noticed.
                if getattr(self, "pump_hold", False) or not self.running:
                    continue
                # The pump never starts by itself. Until the brewer has started it, he is asked, once a step, and
                # nothing heats the mash through the coil (temp_control). His start stands across the rests below,
                # and into the next step, until he stops it or it is stopped for safety.
                if not await self._may_run_pump():
                    await self._wait_for_pump_start()
                    continue
                if getattr(self, "_waiting_for_pump", False):
                    logging.info("PIDHerms: the brewer started the wort pump - circulating")
                self._waiting_for_pump = False
                #switch the pump on
                await self.actor_on(self.agitator)
                # Run the interval, but stay responsive to a hold or a stop.
                # Brewing seconds, like every other duration here - the clock
                # decides how fast those pass.
                reason = await self._pump_wait(self.work_time, sensor_check=True)
                if reason in ("hold", "stopped", "brewer"):
                    # The hold branch at the top of the loop does the switching
                    # off, so it sees a consistent state either way.
                    continue
                if reason == "max_temp":
                    # Announced now, not after the rest that follows.
                    try:
                        self._pump_limit_alert(
                            self.get_sensor_value(self.kettle.sensor).get("value")
                        )
                    except Exception:  # noqa: BLE001 - a read here is not fatal
                        pass

                # Rests are optional. The pumps on plenty of rigs are rated for
                # continuous duty, and the rest is not free: while it is resting
                # the coil holds static wort against hot liquor, which is why
                # the HLT setpoint is clamped during a rest. A brewer who does
                # not need the rest should not pay for it.
                #
                # Upstream documents these two fields only by restating their
                # names, with no stated rationale, so "off" is a perfectly
                # reasonable thing to want.
                if not self.pump_rest_enabled:
                    continue

                # pause pump when active pump Interval is completed
                self._logger.debug("resting pump")
                await self.actor_off(self.agitator)
                # Interruptible for the same reason as the interval above: as a
                # single sleep of the whole rest time, a stop during a rest
                # would wait it out before anything else could happen.
                await self._pump_wait(self.rest_time)
            # If temeprature is above max pump temp, and pump is on, switch it off
            # Staops also the pump if user switches it on and temp is abouve max pump temp
            else:
                self._waiting_for_pump = False
                if pump_on:
                    self._logger.debug("pump max temp reached, pump turned off")
                    await self.actor_off(self.agitator)
                await clock.sleep(1)

    # subroutine that controls temperature via a cascaded PID:
    #   outer (mash) PID -> clamped HLT setpoint -> inner (HLT) PID -> heater power
    async def temp_control(self):
        # Deliberately not actor_on(heater, 0) here. A plain GPIOActor's on()
        # drives the pin HIGH immediately and ignores the power argument, so that
        # call would energize the element before any demand existed.
        #
        # Switching it off instead establishes the same known starting state
        # without the pulse, and matters because actor state survives a restart:
        # without this, an element left on by a previous run would stay on while
        # this loop believed it was off, and nothing here would ever switch it
        # off. The element is switched on below, once the loop asks for heat.
        await self.actor_off(self.heater)
        heater_is_on = False
        heat_percent_old = 0
        sensor_fault_notified = None
        demand_fault_notified = False
        saturated_seconds = 0
        band_warning_sent = False

        while self.running:
            # Before the brewer has said the strike water is in the mash tun, no heat goes through the coil: the
            # element is left to the HLT's own AUTO (BrewStart may be holding the water on it), and switched off
            # only if this loop had it on.
            if not self._strike_water_in():
                if heater_is_on:
                    await self.actor_off(self.heater)
                    heater_is_on = False
                    heat_percent_old = 0
                self.heat_available = False
                await clock.sleep(self.sample_time)
                continue
            # Whenever the wort pump is stopped after the strike water is in -
            # waiting for the brewer to start or restart the pump, or held
            # during dough-in - no heat reaches the mash. Before grain is in
            # (MashIn waiting for wort pump), hold the HLT at its strike-cut
            # target; once grain is present (grain-add hold, after MashIn NEXT,
            # or mid-rest pause), cap the hold at the mash target so the HLT is
            # never heated above the rest. Leave the mash outer PID untouched
            # so its integral does not wind up while nothing flows.
            if getattr(self, "_waiting_for_pump", False) or getattr(self, "pump_hold", False):
                self.heat_available = False
                self._pause_mash_sensor_watch()
                hlt_hold = self._stopped_pump_hlt_target()
                if hlt_hold is None:
                    if heater_is_on:
                        await self.actor_off(self.heater)
                        heater_is_on = False
                        heat_percent_old = 0
                    await clock.sleep(self.sample_time)
                    continue
                self.HLT_Temp, hlt_fault = self._read_trusted_temp(
                    self.sensor, "HLT", hlt_hold
                )
                if hlt_fault:
                    await self.actor_off(self.heater)
                    heater_is_on = False
                    heat_percent_old = 0
                    await self._publish_hlt_setpoint(hlt_hold)
                    if sensor_fault_notified != "hlt":
                        sensor_fault_notified = "hlt"
                        message = "{} - heater turned off".format(hlt_fault)
                        getattr(self, "_logger", logging.getLogger(type(self).__name__)).error(
                            "PIDHerms: %s", message
                        )
                        self.cbpi.notify(
                            "PIDHerms",
                            message,
                            NotificationType.ERROR,
                        )
                    await clock.sleep(self.sample_time)
                    continue
                if sensor_fault_notified == "hlt":
                    self.cbpi.notify(
                        "PIDHerms",
                        "Temperature readings restored - heating resumed",
                        NotificationType.INFO,
                    )
                    sensor_fault_notified = None

                await self._publish_hlt_setpoint(hlt_hold)
                hlt_setpoint = hlt_hold
                heat_percent = self.hlt_pid.calc(self.HLT_Temp, hlt_hold)
                if not math.isfinite(heat_percent):
                    await self.actor_off(self.heater)
                    heater_is_on = False
                    heat_percent_old = 0
                    self.hlt_pid.reset()
                    if not demand_fault_notified:
                        demand_fault_notified = True
                        message = (
                            "The PID's output is not a number - heater turned off. "
                            "Check P, I and D, and HLT_P, HLT_I and HLT_D."
                        )
                        getattr(self, "_logger", logging.getLogger(type(self).__name__)).error(
                            "PIDHerms: %s", message
                        )
                        self.cbpi.notify("PIDHerms", message, NotificationType.ERROR)
                    await clock.sleep(self.sample_time)
                    continue
                if demand_fault_notified:
                    demand_fault_notified = False
                    self.cbpi.notify(
                        "PIDHerms",
                        "The PID's output is a number again - heating resumed",
                        NotificationType.INFO,
                    )
                heater_is_on, heat_percent_old = await self._drive_heater(
                    heat_percent, heater_is_on, heat_percent_old
                )
                if self.pid_logging_enabled():
                    self.log_data("duty", round(float(heat_percent), 2))
                    self.log_data("hlt_setpoint", round(float(hlt_setpoint), 2))
                await clock.sleep(self.sample_time)
                continue
            # Parsed before the sensor reads because the repeated-value watch
            # needs to know whether each reading is expected to be climbing.
            try:
                target_temp = float(self.get_kettle_target_temp(self.id))
                if not math.isfinite(target_temp):
                    target_temp = None
            except (TypeError, ValueError):
                target_temp = None

            # What the outer loop last commanded the HLT to reach. The HLT holds
            # on its own setpoint for most of a rest, so it has exactly the same
            # claim to a settled reading as the mash does.
            hlt_target = getattr(
                getattr(self, "_hlt_kettle", None), "target_temp", None
            )
            # The HLT has its own element, so the pump has no bearing on whether
            # its reading should move: it keeps the strict watch.
            self.HLT_Temp, hlt_fault = self._read_trusted_temp(
                self.sensor, "HLT", hlt_target
            )

            # current mash temperature and its target
            #
            # Read once here rather than relying on the heat_available computed
            # below, which needs current_temp and so cannot exist yet. The pump
            # alone is the right question anyway: heat_available also folds in
            # the HLT gradient, and a mash sitting at the same temperature as
            # the HLT with the pump running genuinely should be flat for a
            # reason the settled band already covers.
            mash_pumping = True
            try:
                mash_pumping = self._pump_is_running()
            except Exception:  # noqa: BLE001 - never fail a read over this
                mash_pumping = True
            current_temp, mash_fault = self._read_trusted_temp(
                self.kettle.sensor, "Mash", target_temp, heat_path_open=mash_pumping
            )

            # Tell anything watching whether heat can actually reach the mash.
            #
            # There is no element in the mash tun - it is heated through a coil
            # in the HLT - so while the HLT is at or below the mash temperature
            # no heat flows, however hard the element is driven. That is the
            # normal state for several minutes after every step change, when the
            # target jumps and the HLT is still where the last rest left it: the
            # mash drifts down, flattens, and only then begins to climb.
            #
            # Without this, the step's heat-stall watch reads that plateau as a
            # dead element and warns at exactly the moment the rig is working
            # hardest. Observed on a running rig: warned 21.5 F short of target,
            # reached target half an hour of brewing time later having climbed
            # the whole way.
            try:
                # Two conditions, not one. A gradient is necessary but not
                # sufficient: the coil only moves heat while wort is actually
                # being pumped through it, so during the pump's rest interval -
                # a minute in every ten on a typical configuration - the mash is
                # thermally isolated no matter how hot the HLT is.
                #
                # Without the pump term the stall watch counts those rests as
                # time the mash should have been rising, which is the same
                # mistake in miniature as the one that made it warn during a
                # step change.
                # Reuses the reading taken for the sensor watch above rather
                # than asking again, so the two cannot disagree about the pump
                # within a single sample.
                pumping = mash_pumping
                self.heat_available = (
                    pumping
                    and self.HLT_Temp is not None
                    and current_temp is not None
                    and self.HLT_Temp > float(current_temp) + self.HEAT_FLOW_MARGIN
                )
            except (TypeError, ValueError):
                self.heat_available = True

            sensor_fault = hlt_fault or mash_fault
            sensor_fault_key = "hlt" if hlt_fault else "mash" if mash_fault else None
            if target_temp is None:
                sensor_fault = sensor_fault or "Mash target temperature is missing"
                sensor_fault_key = sensor_fault_key or "target"

            # Nothing else in this plugin can make a safe heating decision
            # without both temperatures. Do not ride out bad samples on the last
            # known power: a repeated last value is exactly the dangerous fault.
            if sensor_fault:
                self.heat_available = False
                await self.actor_off(self.heater)
                heater_is_on = False
                heat_percent_old = 0
                if target_temp is not None:
                    await self._publish_hlt_setpoint(target_temp)
                elif getattr(self, "_hlt_target_before", None) is not None:
                    await self._publish_hlt_setpoint(self._hlt_target_before)
                if sensor_fault_notified != sensor_fault_key:
                    sensor_fault_notified = sensor_fault_key
                    message = "{} - heater turned off".format(sensor_fault)
                    getattr(self, "_logger", logging.getLogger(type(self).__name__)).error(
                        "PIDHerms: %s", message
                    )
                    self.cbpi.notify(
                        "PIDHerms",
                        message,
                        NotificationType.ERROR,
                    )
                await clock.sleep(self.sample_time)
                continue

            if sensor_fault_notified is not None:
                self.cbpi.notify(
                    "PIDHerms",
                    "Temperature readings restored - heating resumed",
                    NotificationType.INFO,
                )
            sensor_fault_notified = None

            self._fixed_power_alert(current_temp)

            # if current temperature is higher than the defined boil temp, use a fixed
            # heating percent instead of PID values for controlled boiling
            if current_temp >= self.max_boil_temp:
                heat_percent = self.max_output_boil
            # above max pid temp (mashout ramp) use max output until boil temp is reached
            elif current_temp >= self.max_pid_temp:
                heat_percent = self.max_output
            # mash/PID band: cascade control
            else:
                # The band is only a compromise while there is something in the
                # tun worth protecting. During mash-in the tun holds water, so
                # the outer loop is allowed a wider HLT-over-mash offset and the
                # final approach stops crawling. MashInStep clears grain_present
                # at its start and sets it the moment strike temperature is
                # reached, which is exactly the grain-free window.
                #
                # Every attribute here is read with a default. run() sets them,
                # but not every caller goes through run() - the test suites
                # construct this object directly, and so can a plugin. A band
                # optimisation must never be the reason the mash control loop
                # dies.
                active_band = getattr(self, "_active_band", self.delta)
                wanted_band = (
                    self.delta if getattr(self, "grain_present", True)
                    else getattr(self, "mashin_delta", self.delta)
                )
                # With grain in, the HLT comes down to the rest's band as the
                # mash nears its target (_rest_band); at the mash-out, which may
                # go a little over, it is led by _mash_out_band, with no rest band.
                # While water-only after BrewStart heated a strike cut, never
                # drive the HLT hotter than that strike cut (_water_only_hlt_cap).
                water_cap = self._water_only_hlt_cap(target_temp)
                if getattr(self, "grain_present", True):
                    if self._at_mash_out(target_temp):
                        wanted_band = self._mash_out_band()
                    else:
                        wanted_band = self._rest_band(wanted_band, target_temp, current_temp)
                elif water_cap is not None:
                    wanted_band = min(wanted_band, max(self.MIN_REST_BAND, water_cap - target_temp))
                if wanted_band != active_band:
                    try:
                        self.pid.set_output_max(wanted_band)
                        self._active_band = active_band = wanted_band
                        kind = ("grain in" if getattr(self, "grain_present", True)
                                else "water only")
                        if kind != getattr(self, "_band_kind", None):
                            self._band_kind = kind
                            logging.info(
                                "PIDHerms: HLT band now %s %s (%s)",
                                round(wanted_band, 2), self.TEMP_UNIT, kind,
                            )
                    except Exception as e:  # noqa: BLE001
                        logging.error("PIDHerms: could not change band: %s", e)

                # Outer loop: the mash PID's output IS the HLT setpoint offset, in
                # degrees, and the PID itself bounds it to [0, DeltaTemp]. Because the
                # band limit and the PID's anti-windup boundary are the same value, the
                # integral cannot wind up against the cap. Full mash demand targets
                # mash_target + DeltaTemp; as the mash nears its target the offset eases
                # back toward mash_target, so at rest the HLT sits close to the mash.
                if getattr(self, "grain_present", True):
                    self._water_hold_at = None
                if getattr(self, "grain_present", True) or self._water_led(current_temp, target_temp):
                    hlt_setpoint = self._clamp_hlt_setpoint(
                        target_temp + self.pid.calc(current_temp, target_temp),
                        target_temp,
                    )
                else:
                    hlt_setpoint = self._clamp_hlt_setpoint(self._water_hold_at, target_temp)
                if water_cap is not None:
                    hlt_setpoint = min(hlt_setpoint, water_cap)
                if getattr(self, "grain_present", True) and mash_pumping:
                    self._learn_rest_extra(target_temp, current_temp, self.sample_time)

                # Show it. While the cascade is running the HLT is not being
                # held at its own configured target, it is being driven to this
                # - so displaying the configured number is worse than useless,
                # it is a plausible-looking lie.
                await self._publish_hlt_setpoint(hlt_setpoint)

                # If the outer loop has been asking for the full band for a long
                # time, the mash is still short, AND the mash has stopped rising,
                # the band itself is the limit: the rig needs a bigger
                # HLT-to-mash offset than DeltaTemp allows.
                #
                # The "stopped rising" part is what makes this a diagnosis rather
                # than a nuisance. Any ramp from cold sits pinned at the top of
                # the band for as long as the ramp takes - that is the band doing
                # its job, not failing. Warning on saturation alone fired on
                # every heat-up, and a warning that cries wolf gets ignored when
                # it is finally right.
                saturated = (
                    hlt_setpoint >= target_temp + active_band - 1e-9
                    and current_temp < target_temp - 0.5
                )
                if saturated and self._mash_is_climbing(current_temp):
                    # Pinned at the band limit, but the mash is still rising, so
                    # the band is still delivering heat and there is nothing to
                    # warn about. Reset rather than pause: a paused clock still
                    # accumulates on the samples between confirmed rises, and so
                    # warns partway through every ordinary ramp - the exact false
                    # positive this check exists to prevent.
                    saturated_seconds = 0
                elif saturated:
                    saturated_seconds += self.sample_time
                    if saturated_seconds >= self.SATURATION_WARN_SECONDS and not band_warning_sent:
                        band_warning_sent = True
                        if active_band < self.delta - 1e-9:
                            # Held at the rest's band: the mash sits a little
                            # under its target by design rather than risk going
                            # over it, so this is said in the log only.
                            logging.info(
                                "PIDHerms: the mash is holding %.1f %s under its %.1f %s "
                                "target with the HLT at the most Rest_DeltaTemp (%g) allows",
                                target_temp - current_temp, self.TEMP_UNIT, target_temp,
                                self.TEMP_UNIT, getattr(self, "rest_delta", 0.0))
                        else:
                            self.cbpi.notify(
                                "PIDHerms",
                                "DeltaTemp ({}) may be too small for this system - the HLT "
                                "has been held at its limit and the mash has stopped short "
                                "of target. Increase DeltaTemp if the mash cannot hold "
                                "setpoint.".format(self.delta),
                                NotificationType.WARNING,
                            )
                else:
                    saturated_seconds = 0
                    band_warning_sent = False

                # Inner loop: modulate heater power to hold the HLT at the setpoint.
                # HLT_Temp is known valid here - the blind case returned above.
                heat_percent = self.hlt_pid.calc(self.HLT_Temp, hlt_setpoint)

            # A demand that is not a number is a fault, whatever produced it -
            # a gain large enough to overflow the arithmetic, or a PID holding
            # a NaN, which it would otherwise hold for the rest of the brew. The
            # element goes off at once and the brewer is told; both PIDs start
            # again from nothing, so the first decision made from good numbers
            # heats as a new controller would.
            if not math.isfinite(heat_percent):
                await self.actor_off(self.heater)
                heater_is_on = False
                heat_percent_old = 0
                self.pid.reset()
                self.hlt_pid.reset()
                await self._publish_hlt_setpoint(target_temp)
                if not demand_fault_notified:
                    demand_fault_notified = True
                    message = (
                        "The PID's output is not a number - heater turned off. "
                        "Check P, I and D, and HLT_P, HLT_I and HLT_D."
                    )
                    getattr(self, "_logger", logging.getLogger(type(self).__name__)).error(
                        "PIDHerms: %s", message
                    )
                    self.cbpi.notify("PIDHerms", message, NotificationType.ERROR)
                await clock.sleep(self.sample_time)
                continue
            if demand_fault_notified:
                demand_fault_notified = False
                self.cbpi.notify(
                    "PIDHerms",
                    "The PID's output is a number again - heating resumed",
                    NotificationType.INFO,
                )

            heater_is_on, heat_percent_old = await self._drive_heater(
                heat_percent, heater_is_on, heat_percent_old
            )

            # Record what the cascade asked for, when the brewer wants it.
            #
            # Both loops, because this is a cascade and either can be the one
            # that is mistuned: the outer PID turns mash error into an HLT
            # setpoint, the inner one turns HLT error into element duty. A duty
            # curve without the setpoint it was chasing says very little.
            if self.pid_logging_enabled():
                self.log_data("duty", round(float(heat_percent), 2))
                self.log_data("mash_setpoint", round(float(target_temp), 2))
                try:
                    self.log_data("hlt_setpoint", round(float(hlt_setpoint), 2))
                except (TypeError, ValueError, NameError):
                    # hlt_setpoint is only bound on the cascade path; the boil
                    # and fault paths skip it. Missing one series must not cost
                    # the other two.
                    pass

            await clock.sleep(self.sample_time)

    async def _drive_heater(self, heat_percent, heater_is_on, heat_percent_old):
        """Drive the heater actor from what it IS doing, not from what this
        loop last told it to do."""
        actual_on, actual_power, known = self._heater_now()
        if not known:
            actual_on = heater_is_on
            actual_power = heat_percent_old

        if heat_percent > 0:
            if not actual_on:
                await self.actor_on(self.heater, heat_percent)
            elif actual_power != heat_percent:
                await self.actor_set_power(self.heater, heat_percent)
            return True, heat_percent
        await self.actor_off(self.heater)
        return False, 0


    def _heater_now(self):
        """What the heater actor is actually doing: (on, power, known).

        Read rather than remembered. See the call site in temp_control: belief
        about hardware goes stale the moment anything else touches the actor,
        and on a rig the brewer is something else that touches it.

        The driver's state is preferred over the container's, because
        find_by_id returns a container whose `instance` is the driver and
        commands update the instance - reading the container can report off
        while the element is on.

        known=False means "no idea" and must not be read as off, because off
        means command it on. Never raises.
        """
        try:
            registry = getattr(self.cbpi, "actor", None)
            if registry is None:
                return False, None, False
            actor = registry.find_by_id(self.heater)
            if actor is None:
                return False, None, True
            instance = getattr(actor, "instance", None)
            if instance is not None:
                state = getattr(instance, "state", None)
                power = getattr(instance, "power", getattr(actor, "power", None))
            else:
                state = getattr(actor, "state", None)
                power = getattr(actor, "power", None)
            if state is None:
                return False, None, False
            return bool(state), power, True
        except Exception:  # noqa: BLE001
            return False, None, False

    async def run(self):
        self._logger = logging.getLogger(type(self).__name__)
        try:
            # Identify the actuators and establish the heater off BEFORE
            # anything that can fail.
            #
            # Every setting is parsed after this, and setting up can still
            # raise - a Max_Output of 0, which the PID refuses, or a kettle
            # that cannot be resolved. Were the heater resolved after them,
            # run() would go straight to its finally, which looks for the
            # heater with getattr(self, "heater", None), find it had never been
            # assigned, and skip. Not a crash: a silent skip.
            #
            # On a rig driven by hand that is the dangerous case. The brewer
            # switches an element on manually, then starts the kettle logic; a
            # malformed setting aborts the startup; the element keeps running
            # at whatever it was, with no control loop, no sensor being read
            # and no limits - while the interface shows the logic as stopped.
            # actor_off is never called, and a 70% element stays at 70%.
            #
            # Resolving the actuator is the one thing that must happen before
            # anything is allowed to go wrong, because it is what makes the
            # cleanup able to act at all.
            self.kettle = self.get_kettle(self.id)
            self.heater = self.kettle.heater
            self.agitator = self.kettle.agitator
            if self.heater:
                # temp_control() also starts from a known de-energized state.
                # This is the same guarantee, moved to where it still holds
                # when the startup does not finish.
                await self.actor_off(self.heater)

            self.TEMP_UNIT = self.get_config_value("TEMP_UNIT", "C")
            # Each setting left empty is what blank_defaults() says it is.
            blank = self.blank_defaults(self.TEMP_UNIT)
            # A HERMS only moves heat while the HLT is hotter than the wort. A zero or
            # negative band leaves the outer loop no authority at all, so the mash would
            # never reach target. Hold a small floor rather than stalling. This floor
            # only guarantees the loop can act; the offset a given rig actually needs
            # depends on its insulation, hose run and coil, so a band that is too narrow
            # is reported at runtime (see SATURATION_WARN_SECONDS) instead of guessed.
            min_delta = 1.0 if self.TEMP_UNIT == "C" else 2.0

            # A SampleTime or Max_Output that is not a number is its default,
            # and the brewer is told, so the mash still gets its control loop;
            # so is a SampleTime outside MIN_SAMPLE_TIME to MAX_SAMPLE_TIME.
            # Blank is the default, quietly.
            self.sample_time = self._float_prop("SampleTime", blank["SampleTime"])
            if not self.MIN_SAMPLE_TIME <= self.sample_time <= self.MAX_SAMPLE_TIME:
                self._tell_config(
                    "SampleTime is set to {:g}. It has to be from {:g} to {:g} "
                    "seconds, so {:g} is used instead.".format(
                        self.sample_time, self.MIN_SAMPLE_TIME, self.MAX_SAMPLE_TIME,
                        blank["SampleTime"]
                    )
                )
                self.sample_time = float(blank["SampleTime"])
            self.max_output = self._float_prop("Max_Output", blank["Max_Output"])

            # A simulated rig runs its thermal model faster than real time. If the
            # control loop kept deciding once every sample_time REAL seconds while
            # the plant advanced sample_time * scale SIMULATED seconds between
            # decisions, the closed loop under test would not be the one that runs
            # on hardware - it would be the same rig sampled far too slowly, and it
            # limit cycles accordingly.
            #
            # Timing goes through cbpi.api.clock rather than the wall clock, so this
            # loop states its period in brewing seconds and has no idea whether it
            # is being simulated. On hardware the clock is real time.
            #
            # Scaling each sleep here instead would put a simulator's config key
            # into a hardware control path - a setting left at 60 would run a
            # real heater's integral sixty times fast.
            pid_clock = lambda: clock.now() * 1000.0

            self.delta = self._delta_prop()
            if self.delta < min_delta:
                logging.warning(
                    "PIDHerms: DeltaTemp %s is below the usable minimum for a HERMS, "
                    "using %s %s instead", self.delta, min_delta, self.TEMP_UNIT
                )
                self.delta = min_delta

            # Outer loop: mash error -> HLT setpoint offset, in degrees. Bounding the
            # PID's own output by DeltaTemp makes the band limit and the PID's
            # anti-windup boundary the same thing, so the integral cannot wind up
            # against the cap.
            p = self._float_prop("P", blank["P"])
            i = self._float_prop("I", blank["I"])
            d = self._float_prop("D", blank["D"])
            # Guard against a config written for <=0.0.6, where P/I/D were heater-percent
            # gains. Such a value saturates the outer loop almost instantly, which pins
            # the HLT at the top of the band and silently reverts to fixed-offset
            # behaviour. Not unsafe, but not what the cascade is for - so say so plainly.
            if p > self.LEGACY_GAIN_THRESHOLD:
                message = (
                    "P={} looks like an old heater-percent gain. Since 0.0.7 the mash "
                    "P/I/D are degrees of HLT offset per degree of mash error - try "
                    "P=2.0, I=0.005, D=0.0 and put AutoTune values in HLT_P/HLT_I/HLT_D. "
                    "Running as configured, but the HLT will sit at its DeltaTemp limit."
                ).format(p)
                logging.warning("PIDHerms: %s", message)
                self.cbpi.notify("PIDHerms", message, NotificationType.WARNING)
            # calc() returns its previous output until its own sample time has elapsed,
            # so a longer sample time here is all that is needed to slow the outer loop.
            self.pid = PIDArduino(
                self.sample_time * self.OUTER_LOOP_RATIO, p, i, d, 0, self.delta,
                getTimeMs=pid_clock
            )

            # The wider band used while the tun is known to hold only water.
            # Blank means "same as DeltaTemp", so nothing changes for anyone who
            # does not set it. Clamped to at least DeltaTemp: a *narrower* band
            # for mash-in would be a configuration mistake, not an intention.
            # An infinite one would be no band at all.
            self.mashin_delta = max(
                self.delta, self._float_prop("MashIn_DeltaTemp", self.delta)
            )
            # With grain in, the HLT comes down to this over the target as the
            # mash reaches it (_rest_band). Not a number, or not over 0: its
            # default, and the brewer is told.
            self.rest_delta = self._float_prop("Rest_DeltaTemp", blank["Rest_DeltaTemp"])
            if self.rest_delta <= 0:
                self._tell_config(
                    "Rest_DeltaTemp is set to {:g}. It has to be more than 0, so "
                    "{:g} {} is used instead.".format(
                        self.rest_delta, blank["Rest_DeltaTemp"], self.TEMP_UNIT)
                )
                self.rest_delta = float(blank["Rest_DeltaTemp"])
            # True unless a step positively tells us otherwise, so every rest,
            # ramp and mashout behaves exactly as before.
            if not hasattr(self, "grain_present"):
                self.grain_present = True
            if not hasattr(self, "pump_hold"):
                self.pump_hold = False
            # Mash-in only: heat the HLT alone until it nears the mash target.
            # Blank means the pump is wanted from the start, so nothing changes
            # for anyone who does not set it.
            self.mashin_pump_within = None
            within = self.props.get("MashIn_Pump_Within", None)
            if within not in (None, ""):
                try:
                    value = float(within)
                    if math.isfinite(value) and value > 0:
                        self.mashin_pump_within = value
                except (TypeError, ValueError):
                    logging.warning(
                        "PIDHerms: could not parse MashIn_Pump_Within=%r, "
                        "the wort pump is wanted from the start", within
                    )
            self._mashin_pump_started = False
            self._mashin_wait = None
            # Until pump_control has looked, the element waits as if the pump did: it never heats through the coil
            # for a moment before anything has asked whether the wort is moving.
            self._waiting_for_pump = not self._pump_started_by_brewer()
            self._active_band = self.delta
            if self.mashin_delta != self.delta:
                logging.info(
                    "PIDHerms: mash-in band %s %s, rest band %s %s",
                    self.mashin_delta, self.TEMP_UNIT, self.delta, self.TEMP_UNIT
                )

            # Inner loop: HLT error -> heater percent. These are the AutoTune-style gains.
            hp = self._float_prop("HLT_P", blank["HLT_P"])
            hi = self._float_prop("HLT_I", blank["HLT_I"])
            hd = self._float_prop("HLT_D", blank["HLT_D"])
            self.hlt_pid = PIDArduino(self.sample_time, hp, hi, hd, 0, self.max_output,
                                      getTimeMs=pid_clock)
            self._restore_integral()

            # The pump's interval and rest, in seconds. pump_control goes round
            # on these waits, so an interval of no time at all - 0, negative,
            # NaN - would have it go round flat out, re-commanding the pump. A
            # rest of 0 is no rest. An interval or rest that cannot be used is
            # the default instead, and the brewer is told.
            self.work_time = self._float_prop("Rest_Interval", blank["Rest_Interval"])
            if self.work_time <= 0:
                self._tell_config(
                    "Rest_Interval is set to {:g}. The pump's interval has to be "
                    "more than 0 seconds, so {:g} is used instead.".format(
                        self.work_time, blank["Rest_Interval"])
                )
                self.work_time = float(blank["Rest_Interval"])
            self.rest_time = self._float_prop("Rest_Time", blank["Rest_Time"])
            if self.rest_time < 0:
                self._tell_config(
                    "Rest_Time is set to {:g}. The pump's rest can't be less "
                    "than 0 seconds, so {:g} is used instead.".format(
                        self.rest_time, blank["Rest_Time"])
                )
                self.rest_time = float(blank["Rest_Time"])
            # Defaults to resting, so a configuration without the setting still
            # rests its pump. A rest time of zero also disables it, but only
            # after switching the pump off and straight back on again every
            # interval, which is a needless contactor cycle - this skips the
            # rest entirely.
            self.pump_rest_enabled = self.props.get("Pump_Rest", blank["Pump_Rest"]) != "No"
            self.max_output_boil = self._float_prop("Max_Boil_Output", blank["Max_Boil_Output"])

            self.sensor_stale_seconds = self._float_prop(
                "Sensor_Stale_Seconds", blank["Sensor_Stale_Seconds"]
            )
            if self.sensor_stale_seconds <= 0:
                logging.warning(
                    "PIDHerms: Sensor_Stale_Seconds %s is not positive, using %s",
                    self.sensor_stale_seconds, blank["Sensor_Stale_Seconds"]
                )
                self.sensor_stale_seconds = blank["Sensor_Stale_Seconds"]

            # In Celsius here: _temperature_prop() converts them as blank_defaults() does.
            self.max_boil_temp = self._temperature_prop("Max_Boil_Temp", self.BLANK["Max_Boil_Temp"])
            self.max_pid_temp = self._temperature_prop("Max_PID_Temp", self.BLANK["Max_PID_Temp"])
            self.max_pump_temp = self._temperature_prop("Max_Pump_Temp", self.BLANK["Max_Pump_Temp"])
            # Each start announces a limit afresh if the mash is already past it.
            self._limits_announced = set()

            # Resolved at the top of run(), before anything fallible.
            self.sensor = self.props.get("HLT_Sensor", None)

            # Remember the HLT's own setpoint before the cascade starts
            # overwriting the displayed one, so on_stop can put it back and
            # pump-stopped pauses can hold the HLT at it.
            self._hlt_kettle = self._find_hlt_kettle()
            self._last_published_hlt_sv = None
            if self._hlt_kettle is not None:
                self._hlt_target_before = self._hlt_kettle.target_temp
                logging.info(
                    "PIDHerms: publishing the commanded setpoint to '%s' "
                    "(was %s)", self._hlt_kettle.name, self._hlt_target_before
                )

            logging.info(
                "PIDHerms outer P:{} I:{} D:{} band:{} rest band:{} / inner P:{} I:{} D:{} {} {}".format(
                    p, i, d, self.delta, round(self.rest_delta, 2), hp, hi, hd, self.kettle, self.heater
                )
            )

            pump_controller = asyncio.create_task(self.pump_control())
            temp_controller = asyncio.create_task(self.temp_control())
            # Held on self so the finally can reach them.
            #
            # As locals, cancelled only after asyncio.wait() returned normally,
            # they would outlive a cancelled run(): cancel run() while it is
            # awaiting that call - which is what stopping a step does - and
            # those lines never execute, because CancelledError propagates
            # straight past them to the handler below. Both children would
            # survive run() returning, and could then command the heater or the
            # pump back on after the finally has switched them off.
            self._children = (pump_controller, temp_controller)

            # Await both together. Awaiting the pump first would leave a crash in
            # temp_control() unsurfaced while the pump kept running, so run()'s
            # heater-off finally would never be reached and the element would
            # stay on. Cancel the sibling as soon as either one stops.
            done, pending = await asyncio.wait(
                {pump_controller, temp_controller},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            # Re-raise whatever stopped first so it is logged rather than lost.
            for task in done:
                task.result()

        except asyncio.CancelledError as e:
            pass
        except Exception as e:
            logging.error("PIDHerms Error {}".format(e))
        finally:
            self.running = False

            # Stop the children before commanding anything off.
            #
            # Setting running=False does not stop a task already inside an
            # iteration or awaiting an actor command, so switching the heater
            # off first leaves a window in which a surviving child turns it
            # straight back on - after stop() has returned and the interface
            # says the logic is gone.
            for task in getattr(self, "_children", ()):
                if task is not None and not task.done():
                    task.cancel()
            children = [t for t in getattr(self, "_children", ()) if t is not None]
            if children:
                await asyncio.gather(*children, return_exceptions=True)
            self._children = ()

            # Hand the integral on before shutting down, so the next instance to
            # control this kettle - usually the very next step in the profile -
            # does not have to rebuild the steady-state offset from nothing.
            self._remember_integral()

            # Each actuator independently: if one fails, the others are exactly
            # the equipment still running.
            for actor_id in (getattr(self, "heater", None),
                             getattr(self, "agitator", None)):
                if not actor_id:
                    continue
                try:
                    await self.actor_off(actor_id)
                except Exception as e:  # noqa: BLE001
                    logging.error(
                        "PIDHerms could not switch off %s: %s", actor_id, e
                    )

# Based on Arduino PID Library
# See https://github.com/br3ttb/Arduino-PID-Library
class PIDArduino(object):

    def __init__(self, sampleTimeSec, kp, ki, kd, outputMin=float('-inf'),
                 outputMax=float('inf'), getTimeMs=None):
        if kp is None:
            raise ValueError('kp must be specified')
        if ki is None:
            raise ValueError('ki must be specified')
        if kd is None:
            raise ValueError('kd must be specified')
        if float(sampleTimeSec) <= float(0):
            raise ValueError('sampleTimeSec must be greater than 0')
        if outputMin >= outputMax:
            raise ValueError('outputMin must be less than outputMax')

        self._logger = logging.getLogger(type(self).__name__)
        self._Kp = kp
        self._Ki = ki * sampleTimeSec
        self._Kd = kd / sampleTimeSec
        self._sampleTime = sampleTimeSec * 1000
        self._outputMin = outputMin
        self._outputMax = outputMax
        self._iTerm = 0
        # None, not 0, so the first calc() can seed it from the real reading.
        # Starting at 0 made the first derivative term -(Kd * inputValue): with a
        # kettle at 152 F and Kd 23.1 that is about -3500, which clamps the output
        # to zero. Every fresh controller therefore commanded the heater OFF for
        # its first sample, and the kettle logic is rebuilt at every step
        # transition, so that happened at every rest boundary of every brew.
        self._lastInput = None
        self._lastOutput = 0
        self._lastCalc = None

        if getTimeMs is None:
            self._getTimeMs = self._currentTimeMs
        else:
            self._getTimeMs = getTimeMs

    def set_output_max(self, value):
        """Change the output ceiling on a running controller.

        The outer HERMS loop's ceiling IS the HLT-over-mash band, and that band
        should not be the same while the tun holds only water as it is once
        grain is in. Both the clamp and the anti-windup test read _outputMax
        fresh on every calc(), so moving it is safe - but the accumulated
        integral must be brought down with it, or lowering the ceiling would
        leave a term above the new rail that the anti-windup logic then refuses
        to unwind.
        """
        value = float(value)
        if value <= self._outputMin:
            raise ValueError("outputMax must be greater than outputMin")
        self._outputMax = value
        self._iTerm = min(self._iTerm, value)
        self._lastOutput = min(self._lastOutput, value)

    def reset(self):
        """Start again from nothing, as a new controller would: no integral,
        no history, and the next calc() seeded from the reading it is given.
        For a state that is no longer a number, which calc() would otherwise
        carry into every output after it."""
        self._iTerm = 0
        self._lastInput = None
        self._lastOutput = 0
        self._lastCalc = None

    def calc(self, inputValue, setpoint):
        now = self._getTimeMs()
        # First call: seed the history from the reading in hand rather than from
        # zero, and answer immediately instead of waiting out a sample period.
        if self._lastCalc is None:
            self._lastInput = inputValue
            self._lastCalc = now
        elif (now - self._lastCalc) < self._sampleTime:
            return self._lastOutput

        # Compute all the working error variables
        error = setpoint - inputValue
        dInput = inputValue - self._lastInput

        # Anti-windup: stop integrating only when the integral is pushing further
        # into the rail it is already against. Freezing whenever the output is
        # saturated - regardless of direction - would leave a controller that
        # has bottomed out unable to begin recovering until the proportional
        # term alone lifted it off the rail, which on a slow thermal plant is a
        # long steady-state error.
        at_ceiling = self._lastOutput >= self._outputMax
        at_floor = self._lastOutput <= self._outputMin
        winding_up = (at_ceiling and error > 0) or (at_floor and error < 0)
        if not winding_up:
            self._iTerm += self._Ki * error
            self._iTerm = min(self._iTerm, self._outputMax)
            self._iTerm = max(self._iTerm, self._outputMin)

        p = self._Kp * error
        i = self._iTerm
        d = -(self._Kd * dInput)

        # Compute PID Output
        self._lastOutput = p + i + d
        self._lastOutput = min(self._lastOutput, self._outputMax)
        self._lastOutput = max(self._lastOutput, self._outputMin)

        # Log some debug info
        self._logger.debug('P: {0}'.format(p))
        self._logger.debug('I: {0}'.format(i))
        self._logger.debug('D: {0}'.format(d))
        self._logger.debug('output: {0}'.format(self._lastOutput))

        # Remember some variables for next time
        self._lastInput = inputValue
        self._lastCalc = now
        return self._lastOutput

    def _currentTimeMs(self):
        return time.time() * 1000

def setup(cbpi):

    '''
    This method is called by the server during startup 
    Here you need to register your plugins at the server
    
    :param cbpi: the cbpi core 
    :return: 
    '''

    cbpi.plugin.register("PID_HERMS", PID_HERMS)
