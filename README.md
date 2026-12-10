# CBPi4 HERMS PID KettleLogic 

### This Kettle Logic can be used to run a HERMS System with CraftbeerPi4. 

## Mash temperature is controlled via a cascaded (two-loop) PID
- The Kettle logic is intended to be used in a HERMS system with an HLT. Two PID loops work together:
  - **Outer (mash) loop** reads the mash temperature and decides how much hotter than the mash target the HLT should run, within the `DeltaTemp` band.
  - **Inner (HLT) loop** modulates the heater power to hold the HLT at that setpoint.
- This bounds how far the HLT overshoots the mash target (protecting the enzymes in the coil) while eliminating the on/off heater "bang-bang" behaviour of the previous single-loop cap.
- Because the outer loop backs the HLT setpoint off as the mash approaches target, the HLT settles at the smallest offset your system actually needs rather than sitting at a fixed offset above the mash. Widening `DeltaTemp` raises the ceiling, not the resting HLT temperature.
- With grain in, the band narrows near the target: once the mash is at a rest the HLT is held at most `Rest_DeltaTemp` over it (blank: 2 F / 1.1 C), and on the way there at most that plus half of however far under the mash is, never more than `DeltaTemp`. A HERMS can heat the mash but never cool it, so this keeps the heat the HLT holds from carrying the mash over a rest, or over the next step's target at the end of a ramp.
- MashIn's pre-heat holds the HLT while the mash probe catches up. What it does: while the tun holds only water (MashIn, before the malt) and the HLT is already over the mash target - hot strike water just moved across, the rest of it still in the HLT - the HLT is held where it is, and isn't heated further, until the mash probe climbs less than 0.5 F (0.28 C) in 20 seconds; then the outer loop leads the HLT from where it stands. Why: a probe in a thermowell reads hot water late, a minute or more. Led by that late reading, the outer loop heated the HLT well over the water while the probe caught up, so the water went past the pre-heat and the HLT kept more heat than the strike water was heated to, which carried the mash over its first rest. It only comes into play when AUTO reads a probe in the mash, at the tun's outlet: with AUTO on the probe at the HERMS coil's outlet, that probe reads the coil's still wort, at the HLT's temperature, as the water moves, so MashIn asks for the malt at once and there is no pre-heat to hold. It never switches the element on; with the HLT at or under the target the element heats the water as before.
- PID AutoTune (https://github.com/avollkopf/cbpi4-PIDAutoTune) measures mash response to **heater power**, so its output applies to the inner loop only: use it for `HLT_P` / `HLT_I` / `HLT_D`. The outer `P` / `I` / `D` are in different units (see below) and must not be taken from AutoTune.
- Above `Max PID Temp` it heats at max output (mashout ramp); above `Max Boil Temp` it uses the configurable boil power.
- If the HLT sensor stops reading, the heater holds its last power for a few cycles and is then switched off, with a notification. This applies in **every** mode, including the mashout ramp and the boil, where the controller would otherwise command full power without consulting the HLT at all. Nothing else bounds HLT temperature: `Max Boil Temp`, `Max PID Temp` and `Max Pump Temp` are all measured on the **mash** sensor.
- Kettle Agitator (Pump) runs in Automode once you have started it, and can be rested in intervals. It never starts by itself: with CraftBeerPi 4.7.7.post94 or later, AUTO asks you to start it ("Start the wort pump to recirculate.", **Start pump**), once a step, and until you do nothing heats the mash through the coil. Your start stands through its rests and into the next rest step, until you stop it, STOP or ALL OFF, or CraftBeerPi stops it for safety (the dough-in, the sparge, the boil).

![CBPi4 Settings](https://github.com/avollkopf/cbpi4-PIDHerms/blob/main/Settings.png?raw=true)

## Parameters:
- Configurable:
	- P / I / D: parameters of the **mash (outer)** PID. These are in **degrees of HLT offset per degree of mash error**, not heater percent, so AutoTune values do not apply here. Defaults: P=2.0, I=0.005, D=0.0. If a value carried over from 0.0.6 or earlier is detected (P above 20), the plugin warns you in the UI and keeps running - the effect is the old fixed-offset behaviour, not a safety problem.
	- HLT_P / HLT_I / HLT_D: parameters of the **HLT (inner)** PID that holds the HLT at the requested setpoint. These drive heater power, so AutoTune values belong here.
	- Max Output: Maximum Power (%) to be used for PID during Ramp up. If it isn't a number, 100 is used, with a notification.
	- Max Boil Output: Maximum Power during when Boil Temp is reached
	- Max Boil Temp: When Temp is reached,  power is set to Max Boil Output
	- Max PID Temp: PID is not used above this temp and max output is used
	- Rest Intervall: Intervall for pump activity in seconds. It has to be more than 0; anything else is 600, with a notification.
	- Rest Time: Pump Rest Time in seconds. 0 is no rest; less than 0 is 60, with a notification.
	- Pump_Rest: Yes rests the pump for Rest Time every Rest Intervall; No runs it without rests, so the coil never sits full of still wort. Left empty it counts as Yes: set it to No if you want no pump rests. After a rest the pump runs again only while your start stands.
	- SampleTime: 2 or 5 seconds. Determines PID recalcultation frequency. Anything from 1 to 60 seconds works; outside that, or if it isn't a number, 5 is used, with a notification.
	- HLT Sensor: Sensor that measures your HLT temperature
	- DeltaTemp: How far above the mash target the HLT is allowed to run, in degrees. The mash loop raises the HLT setpoint within this band when it wants heat and eases it back toward `mash_target` as the mash reaches setpoint, so at rest the HLT sits close to the mash temperature. How much offset your rig needs depends on insulation, hose length/run, and HERMS coil surface area and efficiency, so there is no universally correct value - tune it to your system. With grain in, `Rest_DeltaTemp` holds the HLT much closer than this near a rest, so DeltaTemp is the ceiling only for the early part of a climb from one rest to the next, and the most the band can open to in a cold room. It is also MashIn's band while the tun holds only water, when MashIn_DeltaTemp is blank. Higher sends hotter wort out of the coil, which is harder on the enzymes, and saves little time; lower than your rig needs leaves the mash short of its target. A HERMS can only move heat while the HLT is hotter than the wort, so values of 0 or less are raised to a small floor. Raise it only when the plugin tells you to: if the HLT is held at DeltaTemp over the target and the mash has stopped short of it for 15 minutes, you get "DeltaTemp (...) may be too small for this system". Default: 3, which is a reasonable starting point in Celsius; blank on a Fahrenheit rig is 5.4. Values below 1 C / 2 F are raised to that floor.
	- MashIn_Pump_Within: Mash In only, while the tun holds water and no grain. The pump stays off and the HLT heats alone until it is within this many degrees of the mash target; then you are asked to start the pump, which runs until the grain goes in. Hot water then circulates through the hoses for the end of the heat-up only. The element runs flat out either way, so the heat-up takes about as long. "Near the target" is judged on the HLT, because the mash probe at the coil outlet reads still water while nothing flows. Set it wider than the element's proportional band, about 100 / HLT_P degrees (7 F at HLT_P 15), or the element backs off while it waits. If the HLT stops warming for 10 minutes while its element is on - the selector on the boil kettle, a dead element or SSR - you are asked for the pump anyway, with a warning. Blank asks for the pump from the start.
	- Rest_DeltaTemp: with grain in, the most the HLT is held over the mash target once the mash has reached it. While the mash is still under the target the HLT may be over it by this plus half of however far under the mash is, up to DeltaTemp. So the HLT comes down as the mash nears the target, and the heat it holds can't carry the mash over a rest, or over the next step's target at the end of a ramp; the wort leaving the coil is no hotter than the HLT, so the enzymes see this little too. In a cold room, where that would hold the mash under the target, the HLT is let up, as far as DeltaTemp, until the mash holds within 0.45 F (0.25 C) of the target by its probe, and it comes back down as the mash reaches it. Blank is 2 F (1.1 C); not a number, or 0 or less, is 2 F too, with a notification. Set it to DeltaTemp or more for the HLT to run as before. Like the rest of the plugin it reads only the mash tun's own sensor and HLT Sensor: a second probe in the mash tun, where a rig has one, is for your eyes, and nothing here reads it. A HERMS can't cool: the water left in the HLT after the strike is still near the strike temperature, so CraftBeerPi heats the strike water a little under the recipe's strike, and the heat left in the HLT brings the mash up to the rest rather than past it.
- Left empty, a setting takes the value in the plugin's `BLANK` table, with the temperature limits, DeltaTemp and Rest_DeltaTemp in the server's unit: on a Fahrenheit rig Max_Pump_Temp and Max_PID_Temp are 190.4, Max_Boil_Temp 208.4, DeltaTemp 5.4 and Rest_DeltaTemp 2. The plugin tells CraftBeerPi these values (`blank_defaults`), so the Hardware page can show them and offer to fill them in. MashIn_DeltaTemp and MashIn_Pump_Within have none: empty, each is a way of working, not a number.

## Tuning, in order

Tune the inner loop first. The outer loop assumes the HLT can hold the setpoint it
is given; if that is not true, nothing above it will behave.

**1. Inner loop (`HLT_P` / `HLT_I` / `HLT_D`)** — these drive heater percent from HLT
error, which is exactly what the PID AutoTune plugin measures. Run AutoTune on the
HLT and put its numbers here. The defaults (117.0795 / 0.2747 / 41.58) are a
reasonable starting point for a typical electric HLT.

Check it before going further: set an HLT target, and confirm it settles without
oscillating or overshooting by more than a degree or so.

The rig these forks are built for runs PID_HERMS with `HLT_P` 20 / `HLT_I` 0.01
(`HLT_D` 0). With 15 / 0.004167 its HLT settled 1.4 to 2.2 F under its own target
through a long rest and held there, steady, and after `Sensor_Stale_Seconds` (600 s on
the rig) the stuck-probe watch took that steady reading for a frozen probe and turned
the element off: 7 to 12 Goldilocks brews in 100 on the bench's Monte Carlo, with AUTO on
the HERMS outlet probe. With 20 / 0.01 the HLT reaches its target and there were none. An
HLT that settles under its target and stays there wants more `HLT_I`, not a longer
`Sensor_Stale_Seconds`. Its mash probe is checked against a reference thermometer before
AUTO is switched to it in the mash (the core's `setup/REBUILD-THE-RIG.md`, part 1,
"Checking a probe"): `REST_HOLD_WITHIN`'s 0.25 F (part 3) assumes a probe checked so.

**2. `DeltaTemp`** — start at 3 (C); blank on a Fahrenheit rig is 5.4. It is the
ceiling on the early part of a climb, while the mash is well under its target, and the
most the HLT is let up to in a cold room; near a rest `Rest_DeltaTemp` holds the HLT
closer. With the rest band, raising it makes a climb only a little faster (under a
minute on a 10 gal batch) and sends hotter wort out of the coil, and MashIn uses it too
while the tun holds only water (unless MashIn_DeltaTemp is set). So raise it only when
the plugin tells you to:

| What you see | What it means | Do |
|---|---|---|
| Mash climbs and reaches the target | correct | nothing |
| You get "DeltaTemp (...) may be too small for this system": the HLT has been held at DeltaTemp over the target, and the mash has stopped short of it, for 15 minutes | the HLT can't keep up with your heat loss at this band | raise by 2 and repeat |
| HLT sits at `mash + DeltaTemp` early in a climb | the band doing its job | nothing |

The warning judges "stopped" on the mash probe's reading smoothed over a minute, which
has to rise 0.25 F (0.14 C) to count as climbing, so a probe flickering a step either
way doesn't hide a stall. The offset your rig needs depends
on insulation, hose run and coil area, so there is no correct value to copy. What you
are looking for is the smallest band that still lets the mash reach its targets.

**3. `Rest_DeltaTemp`** — leave it blank (2 F / 1.1 C) to start. Watch the mash as it
reaches a rest:

| What you see | What it means | Do |
|---|---|---|
| Mash reaches the rest and holds there | correct | nothing |
| Mash goes over the rest as it arrives | the HLT still holds too much heat | lower by 0.5 |
| Mash sits under the rest a long time before the step's timer starts | the band is narrow for your heat loss | raise by 0.5 |

A mash that holds a little under its rest at the HLT's limit is said in the log only
("the mash is holding … under its … target with the HLT at the most Rest_DeltaTemp …
allows"): it is held there on purpose, rather than risk going over. Once the band has
opened to DeltaTemp in a cold room and the mash still stops short, that is the
"DeltaTemp may be too small" warning instead.

In a cold room the HLT is let up until the mash probe reads 0.25 F (0.15 C) under the
rest, and no closer. That is close enough only for a checked probe: a DS18B20 may read
up to 0.5 C off, and one reading low leaves the real mash warmer than it says. Check
your mash probe against a reference thermometer at mash temperature and set its offset
(how: the core's `setup/REBUILD-THE-RIG.md`, part 1, "Checking a probe"). On the bench's
Monte Carlo, with the probe in the mash, this holds the mash about 0.2 F nearer its rests
than 0.45 F did. With a probe checked to within 0.1 C, no brew went more than 0.5 F over
that didn't at 0.45 F; with one up to 0.5 C off, 14 to 21 brews in 100 went more than
0.5 F over, against 4 to 17 at 0.45 F. With AUTO on the HERMS outlet probe the mash
settles further under its rests than this, and the hold point doesn't come into play. It
is in the plugin (`REST_HOLD_WITHIN`), not a setting. It stays inside the step's own
"reached" tolerance (0.5 F / 0.3 C), so the rest's timer starts.

**The mash-out** is led harder, with nothing to set. The step running on this mash tun
counts as the mash-out when its target is 165 F (74 C) or more and it is either named for
a mash out (Mash Out, Mashout, End of Mash, as BeerSmith and the imports name it) or the
last step that heats this mash tun, the sparge and the boil being on other kettles. A
"Mash Out" at 160 F is a rest; so is a 168 F step with another rest after it on the mash
tun, and AUTO with no step running. At the mash-out there is no rest band: the HLT may lead
the target by up to 8 F (4.4 C, `MASH_OUT_LEAD`), or by DeltaTemp where that is more. The
mash may go up to 2 F over a mash-out, as the enzymes are being stopped rather than kept;
every other rest and ramp keeps to 0.5 F. On the bench's Monte Carlo (the rig's settings,
Goldilocks and Test Recipes v5, v6 and v6c, garages 40-80 F, a checked probe and one 0.5 C
off, 100 brews each) the mash-out's timer started in 17 minutes for Goldilocks with the
probe in the mash (27 before) and 12 at the HERMS outlet (16.5), at worst 32 (60), and no
brew went more than 2 F over; a lead of 10 F took 7 in 1600 past it. The HLT ends the
mash-out about a degree hotter, so the sparge water starts up to about 175 F.

**4. Outer loop (`P` / `I` / `D`)** — usually leave these alone. They are in
**degrees of HLT offset per degree of mash error**, so `P = 2.0` means a 1 C mash
error asks for 2 C of HLT offset, bounded by `DeltaTemp` (with grain in, by the rest band
near a target).

| Symptom | Change |
|---|---|
| Mash approaches target very slowly despite HLT having headroom | raise `P` to 3-4 |
| Mash oscillates around target, HLT setpoint visibly hunting | lower `P` to 1.0-1.5 |
| Mash holds slightly below target indefinitely | raise `I` to 0.01 |
| Mash overshoots after a long ramp | lower `I`, or leave `D` at 0 |

Leave `D` at 0 unless you have a specific reason. The inner loop already damps the
response, and derivative on a cascaded outer loop mostly amplifies sensor noise.

> ⚠️ Do not put AutoTune values in `P` / `I` / `D`. AutoTune produces heater-percent
> gains; used here they saturate the outer loop at a few hundredths of a degree of
> error, which pins the HLT at the top of the band and turns the cascade back into
> fixed-offset control. The plugin warns if it sees a `P` above 20.

## Installation:
- sudo pip3 install cbpi4-PIDHerms 
- (or from the GIT repo) -> sudo pip3 install https://github.com/avollkopf/cbpi4-PIDHerms/archive/main.zip

## Requirements:
- CBPi4 Version 4.0.0.45 or later (currently only available from my fork)

Changelog:

- 04.12.26: (0.0.9.post18) The mash-out may go up to 2 F over its target, and gets there sooner. The running step on this mash tun at 165 F (74 C) or more, named for a mash out or the last step that heats this mash tun, has no rest band: the HLT is led by up to 8 F (4.4 C) or DeltaTemp, whichever is more. Every other rest and ramp keeps the 0.5 F rule, and AUTO with no step running keeps the rest band. On the bench's Monte Carlo (the rig's settings, four recipes, garages 40-80 F, both probe positions, a checked probe and one 0.5 C off) the mash-out's timer starts in 8 to 25 minutes in the median, against 12 to 33, at worst 32 against 60 (and 4 in 1600 that never got there), and no brew went more than 2 F over (at most 1.98 F with an unchecked probe, 1.69 F with a checked one). Nothing to set.
- 04.12.26: (0.0.9.post17) In a cold room the rest band holds the mash 0.25 F (0.15 C) under its target by its probe again, not 0.45 F (0.25 C), for a mash probe checked against a reference thermometer. On the bench's Monte Carlo (the rig's settings, the probe in the mash, Goldilocks and Test Recipe v5, garages 40-80 F, CraftBeerPi's strike water cut at 0.65) the rests sit about 0.2 F nearer their targets; with the probe checked to within 0.1 C no brew went more than 0.5 F over a rest that didn't at 0.45 F. With an unchecked probe (up to 0.5 C off) it is worse: 14 to 21 brews in 100 more than 0.5 F over, against 4 to 17. With AUTO on the HERMS outlet probe nothing changes here. README: the rig's HLT_P 20 / HLT_I 0.01, and why.
- 03.12.26: (0.0.9.post16) MashIn's pre-heat no longer goes past its target with a slow mash probe. While the tun holds only water and the HLT is already over the mash target, the HLT is held where the strike water left it until the probe has caught up with the water (it climbs less than 0.5 F in 20 s), then led from there. It only comes into play with AUTO on a probe in the mash; with AUTO on the HERMS outlet probe MashIn asks for the malt as the water moves. On the bench's walk with the rig's 44 s probe and a 500 W/K coil (Test Recipe v5, 80 F garage) the mash had gone 0.64 F over its 126 F rest; now 0.35 F, and all 31 of its mash walks stay within 0.5 F. On those walks the mash takes no longer (a minute less in the middle, at most 3 minutes more); on its Monte Carlo, with tuns losing more heat, the pre-heat takes about 2 minutes longer and the whole mash about 3.
- 03.12.26: (0.0.9.post15) On the way to a rest the HLT may be over the target by Rest_DeltaTemp plus half of however far under the mash still is, not all of it: an HLT left with nearly twice the mash's heat (a step mash's second rest), a strong coil and a mash probe half a minute behind otherwise carried the mash more than 0.5 F past the rest once the element was off. A climb's end takes about 2 minutes longer. The "DeltaTemp may be too small" warning now comes with a real probe: the mash counts as still climbing only once its reading, smoothed over a minute, has risen 0.25 F (0.14 C), not 0.05, so a probe flickering a step, or a mash creeping a few tenths of a degree an hour, no longer hides a stopped mash. On the bench's Monte Carlo every mash out that stopped short was warned about, and nothing else. README: what DeltaTemp does, and to raise it only when this warning says so.
- 03.12.26: (0.0.9.post14) In a cold room the rest band holds the mash 0.45 F (0.25 C) under its target by its probe, not 0.25 F (0.15 C): a mash probe's own error (a DS18B20 may read up to 0.5 C off) can put the real mash more than 0.5 F over the target when it is held closer.
- 02.12.26: (0.0.9.post13) The mash no longer goes over a rest. New `Rest_DeltaTemp` (blank: 2 F, 1.1 C): with grain in, the HLT is held at most that much over the mash target once the mash is there, and while the mash is still under, that plus however far under it is, up to DeltaTemp - so the HLT comes down as the mash nears a rest, or the next step's target at the end of a ramp, and its heat can't carry the mash over. In a cold room the HLT is let up, as far as DeltaTemp, until the mash holds within a quarter of a degree F of the target. It reads only the mash tun's own sensor and HLT_Sensor, as before; a second mash probe, where a rig has one, is for the brewer's eyes and nothing reads it. The pump and the element are switched as before; only the HLT's setpoint is lower. Set Rest_DeltaTemp to DeltaTemp or more for the HLT as before.
- 25.11.26: (0.0.9.post12) The pump's loop waits a second after the brewer stops the pump before it looks again, so it can never go round without letting the rest of CraftBeerPi run.
- 25.11.26: (0.0.9.post11) The wort pump never starts by itself. When AUTO wants it and you haven't started it, CraftBeerPi asks, once a step: "Start the wort pump to recirculate.", with **Start pump**; your own press of the pump answers it too. Until you start it the HLT element isn't driven for the mash, so no heat goes through the coil without flow. Your start stands through the pump's rests and into the next step; stopped by your own press during a step, it isn't asked for again in that step (the step's second line says it's off). The dough-in hold, the sparge and the boil stop it, and the next step asks again. MashIn_Pump_Within now says when you are asked. With an older CraftBeerPi nothing changes.
- 25.11.26: (0.0.9.post10) Nothing is pumped into the mash tun, and nothing heats it through the coil, before the brewer has said its strike water is in it (CraftBeerPi 4.7.7.post76 on: his NEXT or answer out of BrewStart or a MashIn on the HLT, his START of a mash tun step, his own press of the wort pump or of this AUTO, or **Water's in**). Until then, with AUTO on, the wort pump stays off (switched off once if it was running), the HLT element is left to the HLT's own AUTO, and CraftBeerPi shows "Wort pump held" with **Water's in**; within a second of the word it circulates and heats as before. With an older CraftBeerPi nothing changes.
- 16.11.26: (0.0.9.post9) The plugin tells CraftBeerPi what it uses for each setting left empty (`blank_defaults`), for CraftBeerPi 4.7.7.post41 or later to show and fill in. The control loops read their empty values from the same table, so the two can't differ. No change in behaviour.
- 15.11.26: (0.0.9.post8) When the PIDs ask for no heat, the element is switched off on that decision. It used to keep its last duty for two more decisions, 10 seconds at SampleTime 5. A `Rest_Interval` of 0 or less could freeze CraftBeerPi, with `Pump_Rest` set to No; it is now 600, with a notification, and the pump's loop always lets the rest of CraftBeerPi run. A setting that is not a number, such as "nan" or "inf", is replaced by its default, with a notification, instead of reaching the PIDs or the limits. That includes `SampleTime` and `Max_Output`, which used to stop AUTO starting; a `SampleTime` outside 1 to 60 seconds is 5. If a PID's output is ever not a number, the element is switched off, with a notification, and both PIDs start again.
- 13.11.26: (0.0.9.post7) Comments describe the code. No change in behaviour.
- 27.10.26: (0.0.9.post6) New `MashIn_Pump_Within`: during Mash In the pump can wait while the HLT heats alone, and start once the HLT is within that many degrees of the mash target - so an unattended heat-up circulates hot water for its last part only. While it waits the plugin watches the HLT itself, because the step's heat-stall watch is rightly told that no heat can reach the mash: ten minutes without warming, element on, starts the pump with a warning. Blank changes nothing.
- 17.09.26: (0.0.8) Fixed two paths that could drive the element with no valid HLT reading. The HLT failure check now runs before every heating mode - previously it sat inside the PID branch only, so above Max PID Temp or Max Boil Temp the code commanded full or boil power without ever checking the HLT, and a dead probe meant the heater ran blind indefinitely. Nothing else bounds HLT temperature, since Max Boil Temp, Max PID Temp and Max Pump Temp are all measured on the mash sensor. Also, run() awaited the pump task before the temperature task, so a crash in temperature control was never surfaced while the pump kept running and the heater-off never executed; both tasks are now awaited together and either one stopping cancels the other.
- 15.09.26: (0.0.7) Fixed DeltaTemp having no usable effect at its old default. The outer PID now emits the HLT offset directly in degrees and is bounded by DeltaTemp, so the band limit and the PID's anti-windup boundary are the same value. DeltaTemp defaults to 3 C / 5 F and values <= 0 are floored, since a HERMS cannot transfer heat without a positive offset. The outer P/I/D are now in degrees-of-offset per degree-of-error (defaults 2.0 / 0.005 / 0.0) - AutoTune values apply to HLT_P/HLT_I/HLT_D only. The outer loop now runs slower than the inner loop as cascade control requires, a too-narrow DeltaTemp is detected and reported, and a lost HLT sensor now switches the heater off instead of heating unbounded.

- 29.07.26: (0.0.6) Reworked the HLT control into a cascaded (two-loop) PID. The mash (outer) PID now sets a clamped HLT setpoint within the DeltaTemp band and a new HLT (inner) PID modulates heater power to hold it. This removes the on/off heater chatter of the previous cap and bounds HLT overshoot. Added HLT_P/HLT_I/HLT_D parameters for the inner loop. (Note: this release also removed the DeltaTemp <= 0 handling added in 0.0.5, which left the default configuration unable to heat; fixed in 0.0.7.)

- 29.07.26: (0.0.5) DeltaTemp is now a proper ceiling: values <= 0 disable the cap and run a pure mash-temp PID instead of pausing all heating (previous behaviour with the default of 0 stalled the mash). Clarified the DeltaTemp description, narrowed a bare except and removed an unused import. (Superseded by 0.0.6/0.0.7, which handle DeltaTemp <= 0 by flooring it instead.)

- 11.05.22: (0.0.4) Updated README (removed cbpi add)
- 10.05.22: (0.0.3) Removed cbpi dependency
- 21.11.21: (0.0.2) Plugin can now use actor power incl. PWM actors
- 23.09.21: (0.0.1) Initial commit
