"""
remote_actions.py
-------------------
Standalone, network-agnostic remote-action registry and dispatcher for
MegaOke.

Purpose
-------
Today, `handle_remote_command(self, action, payload)` in main.py is a long
if/elif chain that hardcodes every remote-originated command directly
inside KaraokeApp. That makes it impossible for any other module to add
a new remote action without editing main.py, and makes the action-name
vocabulary a moving target scattered across the codebase.

This module replaces that chain with a small **registry**: any part of
the application (main.py itself, or a future module such as a dedicated
bgv.py) can register a handler function under a canonical action name
(and, optionally, one or more aliases), and remote-originated commands
are dispatched by simple name lookup instead of a hardcoded chain.

This file does NOT implement any actual playback/queue/BGV logic. It only
provides:
    1. The registry + dispatch mechanism (RemoteActionRegistry).
    2. The canonical action-name / alias mapping table (ACTION_ALIASES),
       which is the "easily changeable config" requested -- edit this
       dict to add/rename/alias an action without touching dispatch
       logic anywhere else.

main.py is expected to, in a later step, create ONE shared
RemoteActionRegistry instance and register its existing behaviors into
it (e.g. `registry.register("vol_up")(self.on_volume_up)`), then replace
the body of `handle_remote_command()` with a single call to
`registry.dispatch(action, payload, app=self)`. None of that wiring is
done here -- this file stands alone until that step, per the project's
"one file per response" rule.

Design notes / assumptions (kept minimal, consistent with queue_manager.py)
-----------------------------------------------------------------------
- Alias support IS included. Rationale discussed in planning: the JS
  reference (network.js) uses a partially different action-name
  vocabulary for the same underlying operations (e.g. "play_pause" vs
  Python's separate "play"/"pause", "pitch" vs "key", "queue"/"insert"
  vs "reserve"/"priority", "cancel" vs "remove", "skip" vs "next",
  "restart" vs "replay"). Supporting aliases means either vocabulary can
  reach the same handler without forcing a rename anywhere, and without
  the registry ever needing two handler functions for one operation.
- Every canonical action from the current main.py `handle_remote_command`
  is represented here: vol_up, vol_down, play, pause, stop, next,
  toggle_mode, switch_bgv, replay, mpxch, projector, reserve, priority,
  remove, key, tempo, melody.
- The BGV action-namespace split proposed earlier (bgv_cycle_mode,
  bgv_next_folder, bgv_set_mode, bgv_camera_toggle) is included as
  canonical names, with "switch_bgv" kept as a working alias pointing at
  bgv_next_folder so existing behavior/wording isn't silently dropped.
- New actions with no current Python equivalent, sourced from the JS
  reference, are included as canonical names but are NOT assumed to have
  handlers yet: search_toggle, search_input, setup_toggle,
  clock_request, get_database. Registering handlers for these is a
  later decision, not made here -- this file only reserves their names
  in the alias table so the vocabulary is settled up front.
- Dispatch calls handlers as `handler(app, payload)`, mirroring the
  existing `handle_remote_command(self, action, payload)` signature so
  wiring main.py into this later requires minimal rewriting of handler
  bodies -- the `app` object standing in for `self`.
- No networking/transport code lives here. This module has no idea
  whether an action originated from a WebSocket, a local keypress, or a
  unit test calling dispatch() directly -- and it should stay that way.
- Unknown / unregistered action names never raise by default; dispatch()
  returns a small result object indicating what happened, so a bad or
  stale command from a remote can never crash the host. A raising
  variant is available for callers (e.g. tests) that want strict
  behavior instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional


# ---------------------------------------------------------------------------
# Canonical action names
# ---------------------------------------------------------------------------
# This is the single source of truth for "what remote actions exist."
# Every canonical name below is a plain string constant so callers can
# reference e.g. ACTION_VOL_UP instead of the raw literal "vol_up",
# catching typos at import time rather than at dispatch time.

# --- Transport / playback ---
ACTION_PLAY = "play"
ACTION_PAUSE = "pause"
ACTION_PLAY_PAUSE = "play_pause"   # JS-reference combined toggle; no direct
                                    # Python equivalent yet -- reserved name.
ACTION_STOP = "stop"
ACTION_NEXT = "next"
ACTION_REPLAY = "replay"
ACTION_TOGGLE_MODE = "toggle_mode"

# --- Audio controls ---
ACTION_VOL_UP = "vol_up"
ACTION_VOL_DOWN = "vol_down"
ACTION_VOLUME = "volume"           # JS-reference absolute-set variant;
                                    # reserved name, no handler assumed yet.
ACTION_KEY = "key"                 # transpose
ACTION_TEMPO = "tempo"
ACTION_MELODY = "melody"
ACTION_MPX = "mpxch"               # multiplex/channel mode cycle

# --- Queue management ---
ACTION_RESERVE = "reserve"
ACTION_PRIORITY = "priority"
ACTION_REMOVE = "remove"

# --- BGV (background video) namespace split ---
ACTION_BGV_CYCLE_MODE = "bgv_cycle_mode"       # matches F7's cycle_background_mode()
ACTION_BGV_NEXT_FOLDER = "bgv_next_folder"     # matches current switch_video_folder()
ACTION_BGV_SET_MODE = "bgv_set_mode"           # direct-set with payload naming target mode
ACTION_BGV_CAMERA_TOGGLE = "bgv_camera_toggle" # dedicated camera on/off

# --- Misc existing Python-only actions ---
ACTION_PROJECTOR = "projector"

# --- Reserved for future wiring (named now so the vocabulary is settled) ---
ACTION_SEARCH_TOGGLE = "search_toggle"
ACTION_SEARCH_INPUT = "search_input"
ACTION_SETUP_TOGGLE = "setup_toggle"
ACTION_CLOCK_REQUEST = "clock_request"
ACTION_GET_DATABASE = "get_database"


# ---------------------------------------------------------------------------
# Alias table
# ---------------------------------------------------------------------------
# Maps an alias string -> the canonical action name it should resolve to.
# This is the "easily changeable mapping" requested: to add a new alias
# for an existing action, add one line here. To rename a canonical action
# everywhere at once, only ACTION_* constants above need updating (aliases
# still point at the same underlying string value via the constant).
#
# A canonical action name is always valid on its own and does not need an
# entry here -- this table only needs to list the EXTRA spellings that
# should resolve to it.
ACTION_ALIASES: Dict[str, str] = {
    # JS-reference combined toggle folds into Python's existing play/pause
    # split. Both directions are kept distinct as canonical names above;
    # "play_pause" itself is left as its own canonical action (not an
    # alias) since it has genuinely different semantics (toggle) from
    # "play" (start/resume) or "pause" (pause only) -- a handler for it
    # is a later decision, not assumed here.

    # --- next / skip ---
    "skip": ACTION_NEXT,

    # --- replay / restart ---
    "restart": ACTION_REPLAY,

    # --- reserve / queue ---
    "queue": ACTION_RESERVE,

    # --- priority / insert ---
    "insert": ACTION_PRIORITY,

    # --- remove / cancel ---
    "cancel": ACTION_REMOVE,

    # --- key / pitch ---
    "pitch": ACTION_KEY,

    # --- BGV: keep old wording working ---
    "switch_bgv": ACTION_BGV_NEXT_FOLDER,
}


# ---------------------------------------------------------------------------
# Registry / dispatch mechanism
# ---------------------------------------------------------------------------

RemoteActionHandler = Callable[..., Any]
"""
A registered handler is called as `handler(app, payload)`.
`app` is whatever context object the caller of dispatch() passes in
(expected to be the KaraokeApp instance once main.py is wired up, but
the registry itself has no dependency on that type).
`payload` is whatever accompanied the remote command (may be None).
"""


@dataclass
class DispatchResult:
    """
    Returned by RemoteActionRegistry.dispatch(). Lets a caller distinguish
    "ran successfully", "ran but the handler itself raised", and "no
    handler was registered for this action" without needing dispatch()
    to raise exceptions for the (very common, and not truly exceptional)
    case of an unknown or not-yet-wired-up action name.
    """
    action: str
    resolved_action: str
    handled: bool
    result: Any = None
    error: Optional[BaseException] = None

    @property
    def ok(self) -> bool:
        """True only if a handler was found AND it did not raise."""
        return self.handled and self.error is None


class UnknownRemoteActionError(Exception):
    """
    Raised only by dispatch_strict(); never raised by the normal
    dispatch() path, since a stray/stale remote command must never be
    able to crash the host application.
    """
    pass


class RemoteActionRegistry:
    """
    Holds the mapping of canonical action name -> handler function, plus
    the alias table used to resolve alternate spellings to a canonical
    name before lookup.

    Usage (illustrative only -- actual wiring happens in main.py later):

        registry = RemoteActionRegistry()

        @registry.register(ACTION_VOL_UP)
        def _handle_vol_up(app, payload):
            app.on_volume_up()

        registry.dispatch(ACTION_VOL_UP, None, app=some_app_instance)

    Multiple independent registries can exist if ever useful (e.g. one
    for tests), but the intended production usage is a single shared
    instance that every module registers its handlers into.
    """

    def __init__(self, aliases: Optional[Dict[str, str]] = None):
        self._handlers: Dict[str, RemoteActionHandler] = {}
        # A registry gets its own copy of the alias table so a caller can
        # override/extend aliases per-instance without mutating the
        # module-level default table shared by everyone else.
        self._aliases: Dict[str, str] = dict(ACTION_ALIASES if aliases is None else aliases)

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, action_name: str, aliases: Optional[List[str]] = None):
        """
        Decorator form of registration:

            @registry.register(ACTION_VOL_UP)
            def handler(app, payload):
                ...

        `aliases`, if given, are additional alias strings that should
        also resolve to `action_name` -- merged into this registry's
        alias table alongside anything already in ACTION_ALIASES.
        Returns the original function unmodified so it can still be
        called directly/tested outside of the registry if desired.
        """
        def _decorator(func: RemoteActionHandler) -> RemoteActionHandler:
            self.register_handler(action_name, func, aliases=aliases)
            return func
        return _decorator

    def register_handler(
        self,
        action_name: str,
        handler: RemoteActionHandler,
        aliases: Optional[List[str]] = None,
    ) -> None:
        """
        Non-decorator form of registration, for callers that already have
        a function/bound-method reference rather than defining one inline
        (e.g. `registry.register_handler(ACTION_VOL_UP, self.on_volume_up)`
        from within KaraokeApp.__init__ once main.py is wired up).

        Registering a handler for an action_name that already has one
        REPLACES the previous handler rather than raising, since the
        intended usage allows a later module to intentionally override
        an earlier registration (e.g. a future dedicated bgv.py
        overriding a default placeholder). If strict "no duplicate
        registration" behavior is ever wanted, that policy can be added
        here later without changing the public call signature.
        """
        self._handlers[action_name] = handler
        if aliases:
            for alias in aliases:
                self._aliases[alias] = action_name

    def unregister(self, action_name: str) -> bool:
        """
        Removes the handler for `action_name` if present. Returns True if
        something was actually removed, False if there was nothing
        registered under that name. Aliases pointing at this action name
        are left in the alias table (they will simply resolve to an
        action with no handler again, which dispatch() already handles
        safely).
        """
        if action_name in self._handlers:
            del self._handlers[action_name]
            return True
        return False

    def add_alias(self, alias: str, action_name: str) -> None:
        """Adds or overwrites a single alias -> canonical-action mapping."""
        self._aliases[alias] = action_name

    # ------------------------------------------------------------------
    # Resolution / inspection
    # ------------------------------------------------------------------

    def resolve(self, action: str) -> str:
        """
        Resolves an incoming action string (which may be a canonical name
        already, or an alias) down to its canonical name. If `action` is
        not a known alias, it is returned unchanged -- this lets brand
        new canonical action names work immediately without needing an
        alias-table entry for themselves.
        """
        return self._aliases.get(action, action)

    def is_registered(self, action: str) -> bool:
        """True if the resolved canonical action currently has a handler."""
        return self.resolve(action) in self._handlers

    def registered_actions(self) -> List[str]:
        """Returns a list of all canonical action names that currently have a handler."""
        return list(self._handlers.keys())

    def known_aliases(self) -> Dict[str, str]:
        """Returns a shallow copy of the current alias table (alias -> canonical)."""
        return dict(self._aliases)

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def dispatch(self, action: str, payload: Any = None, app: Any = None) -> DispatchResult:
        """
        Resolves `action` (canonical or alias) and, if a handler is
        registered, calls it as `handler(app, payload)`.

        Never raises on account of an unknown action or a failing
        handler -- both cases are reported back via the returned
        DispatchResult instead, so a single bad remote command can never
        take down the broadcast loop or the rest of the app. Callers
        that DO want exceptions to propagate (e.g. unit tests) should
        use dispatch_strict() instead.
        """
        resolved = self.resolve(action)
        handler = self._handlers.get(resolved)

        if handler is None:
            return DispatchResult(
                action=action,
                resolved_action=resolved,
                handled=False,
            )

        try:
            result = handler(app, payload)
            return DispatchResult(
                action=action,
                resolved_action=resolved,
                handled=True,
                result=result,
            )
        except Exception as exc:  # noqa: BLE001 - intentionally broad; see docstring
            return DispatchResult(
                action=action,
                resolved_action=resolved,
                handled=True,
                error=exc,
            )

    def dispatch_strict(self, action: str, payload: Any = None, app: Any = None) -> Any:
        """
        Same resolution/calling behavior as dispatch(), but raises instead
        of swallowing problems:
            - UnknownRemoteActionError if no handler is registered.
            - Whatever exception the handler itself raised, un-wrapped.

        Intended for tests and any internal call site that specifically
        wants failures to be loud rather than silently reported, unlike
        the production remote-command path which should always prefer
        dispatch().
        """
        resolved = self.resolve(action)
        handler = self._handlers.get(resolved)
        if handler is None:
            raise UnknownRemoteActionError(
                f"No handler registered for action {action!r} "
                f"(resolved to {resolved!r})"
            )
        return handler(app, payload)


# ---------------------------------------------------------------------------
# Default shared registry
# ---------------------------------------------------------------------------
# A ready-to-use, module-level registry instance so main.py (and any other
# module later) can simply `from remote_actions import default_registry`
# and register into it, rather than every caller needing to construct and
# pass around its own RemoteActionRegistry instance. Nothing about this
# module requires using the shared instance -- constructing a private
# RemoteActionRegistry() is equally valid wherever isolation is wanted
# (e.g. tests).
default_registry = RemoteActionRegistry()