"""THE WITNESS -- plain-language names for engine waypoints.

The console's witness stamps carry raw enum names (RENDER_START,
SWAP_RET, FENCE_IN...). Those are Ghost's vocabulary, for verdict
work; they stay in the feed, the captures and the exports. What
Nate reads across the room is a human phase instead -- this module
is the one translation table, shared by the live banner, the
session summaries and the library, so the words never drift apart.

The mapping is deliberately coarse. A waypoint says where the
engine was last seen, not what the game was doing in story terms;
the phrases below are the honest plain versions of that ("between
frames" is exactly where Sam's terminal park lived -- after the
swap returned, before the next frame began).
"""

# Engine-layer waypoints (SeriousSam.cpp DoGame) and the submission
# layer's (Gfx_CTR.cpp), per Sam B31's stamp census. Ports that
# adopt The Witness later bring their own waypoint names; anything
# unlisted falls back to a humanized version of the raw name.
_PHASES = {
    # the between-frames segment: swap done, next frame not begun
    "FRAME_BEGIN": "between frames",
    "SWAP_CALL": "between frames",
    "SWAP_RET": "between frames",
    "ENDFRAME": "between frames",
    # the render segment proper
    "RENDER_START": "in game, drawing",
    "RENDER_END": "in game, drawing",
    "BEGINFRAME": "in game, drawing",
    "SUBMIT": "in game, drawing",
    "UPLOAD": "in game, drawing",
    # GPU synchronisation
    "REWIND": "in game, waiting on the GPU",
    "FENCE_IN": "in game, waiting on the GPU",
    "FENCE_OUT": "in game, waiting on the GPU",
}


def humanize(name):
    """'RENDER_START' -> 'render start'; None/'' -> 'unknown'."""
    if not name:
        return "unknown"
    return name.replace("_", " ").lower()


def plain_waypoint(name):
    """Plain-language phase for a raw waypoint name.

    Known waypoints map to the coarse human phases; anything else
    is humanized rather than shown raw, so the banner never speaks
    enum at Nate -- the raw name is one glance away in the feed.
    """
    if not name:
        return "unknown"
    return _PHASES.get(name) or humanize(name)
