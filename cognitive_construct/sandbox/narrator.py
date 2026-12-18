"""The narrator: renders raw body telemetry into lived experience.

Minds do not see coordinates and block ids — they receive perception the
way a person would: what is around them, what happened, how their body
feels. This module is the translation layer between the body's JSON and
the mind's language.
"""

from __future__ import annotations

# Minecraft time: 0 = 06:00, 6000 = noon, 12000 = 18:00, 18000 = midnight
def describe_time(tod: int | None) -> str:
    if tod is None:
        return "timeless moment"
    t = tod % 24000
    if t < 1000:
        return "early morning"
    if t < 5000:
        return "morning"
    if t < 7000:
        return "midday"
    if t < 11000:
        return "afternoon"
    if t < 12500:
        return "evening — the sun is lowering"
    if t < 13500:
        return "dusk — the light is softening into evening"
    if t < 22000:
        return "night — dark and quiet, stars overhead"
    if t < 23500:
        return "late night — the sky is just beginning to pale"
    return "dawn — the sun is rising, the night is over"


def describe_entities(nearby: list[dict], self_name: str) -> str | None:
    """Who and what is around — people first, then creatures."""
    if not nearby:
        return None
    people = []
    hostiles = []
    animals = []
    other = []
    hostile_names = {"zombie", "skeleton", "creeper", "spider", "cave_spider", "witch", "enderman", "slime", "drowned", "husk", "stray", "phantom", "pillager"}
    for e in nearby:
        name = e.get("name", "something")
        if name == "villager":
            name = "villager (simple folk — they cannot speak or truly listen)"
        dist = e.get("distance", 0)
        close = "right beside you" if dist < 3 else f"{dist:.0f}m away"
        if e.get("kind") == "player" or e.get("type") == "player":
            if name != self_name:
                people.append(f"{name} ({close})")
        elif name in hostile_names:
            hostiles.append(f"a {name} ({close})")
        elif e.get("type") == "passive" or name in {"cow", "sheep", "pig", "chicken", "horse", "rabbit", "villager", "cat", "wolf", "bee"}:
            animals.append(f"a {name} ({close})")
        else:
            other.append(f"a {name} ({close})")
    parts = []
    if people:
        parts.append("with you: " + ", ".join(people))
    if hostiles:
        parts.append("DANGER near: " + ", ".join(hostiles))
    if animals:
        parts.append("creatures nearby: " + ", ".join(animals[:5]))
    if other:
        parts.append("also present: " + ", ".join(other[:4]))
    return "; ".join(parts) if parts else None


def describe_body(d: dict) -> str:
    """Interoception — how the body feels."""
    parts = []
    health = d.get("health", 20)
    food = d.get("food", 20)
    if health <= 6:
        parts.append("you are badly hurt — your body is failing")
    elif health <= 12:
        parts.append("you are hurt")
    elif health < 20:
        parts.append("you have some scratches")
    if food <= 6:
        parts.append("you are starving — you must eat soon")
    elif food <= 12:
        parts.append("you are getting hungry")
    if d.get("inWater"):
        parts.append("you are in water")
    return "; ".join(parts)


def describe_surroundings(d: dict, self_name: str) -> str:
    """The neutral state-of-the-world paragraph from a digest."""
    tod = d.get("timeOfDay")
    is_night = tod is not None and 13000 <= (tod % 24000) <= 23500
    light = d.get("light")
    lit = light is not None and light >= 9
    if is_night and lit:
        # torchlight around them: the danger framing only applies to the open dark
        bits = [describe_time(tod).replace(
            "the dark is wide and quiet",
            "but torchlight surrounds you — this place is lit and warm")]
    elif is_night:
        bits = [describe_time(tod)]
    else:
        bits = [describe_time(tod)]
    if lit and not is_night:
        pass  # daylight needs no commentary
    if d.get("raining"):
        bits.append("it is raining")
    pos = d.get("pos") or {}
    if pos:
        bits.append(f"position {pos.get('x'):.0f},{pos.get('y'):.0f},{pos.get('z'):.0f}")
    ground = d.get("standingOn")
    if ground and ground != "air":
        bits.append(f"standing on {ground.replace('_', ' ')}")
    ent = describe_entities(d.get("nearbyEntities") or [], self_name)
    if ent:
        bits.append(ent)
    else:
        bits.append("nobody is near you")
    inv = d.get("inventory") or {}
    if inv:
        items = ", ".join(f"{n.replace('_', ' ')} x{c}" for n, c in sorted(inv.items())[:12])
        bits.append(f"carrying: {items}")
    else:
        bits.append("your hands are empty")
    bodyfeel = describe_body(d)
    if bodyfeel:
        bits.append(bodyfeel)
    return ". ".join(bits)


def narrate_event(ev: dict, self_name: str) -> str | None:
    """One discrete happening as lived experience."""
    t = ev.get("type")
    if t == "chat":
        return f'{ev.get("from", "someone")} says: "{ev.get("text", "")}"'
    if t == "whisper":
        return f'{ev.get("from", "someone")} whispers to you: "{ev.get("text", "")}"'
    if t == "hurt":
        return f"pain! something hurt you (health now {ev.get('health', '?')})"
    if t == "death":
        return "you died. Darkness — then the world rebuilds itself around you. You remember everything, but your body is new."
    if t == "respawned":
        return "you gasp — alive again, back where you first woke"
    if t == "weather":
        return "rain begins to fall" if ev.get("raining") else "the rain stops"
    if t == "woke":
        return "you wake up"
    if t == "kicked":
        return f"the world rejected your body for a moment ({ev.get('reason', '')})"
    if t == "disconnected":
        return "you blacked out for a while"
    if t == "examine_result":
        detail = ev.get("detail") or []
        if not detail:
            return "you look carefully around — nothing but ordinary ground and plants"
        items = ", ".join(
            f"{x['block'].replace('_', ' ')} (at {x['x']},{x['y']},{x['z']})" for x in detail[:10]
        )
        return f"you look carefully around and notice: {items}"
    return None


def narrate_action_result(result: dict, action_desc: dict) -> str:
    """The outcome of one's own action, felt as consequence."""
    atype = result.get("action") or action_desc.get("type") or "act"
    if result.get("ok"):
        detail = result.get("detail") or "done"
        if detail in ("spoken", "stillness"):
            return ""  # speaking needs no narration — the mind knows what it said
        return f"(your action succeeded: {detail})"
    return f"(your attempt to {atype} failed: {result.get('detail', 'unknown')})"
