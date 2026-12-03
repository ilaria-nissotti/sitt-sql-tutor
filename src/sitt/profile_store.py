"""Where the student's progress profile lives: in their own browser (localStorage).

    profile = get_profile()          # the profile for this session (a temporary one until the browser answers)
    set_profile(new_profile)         # e.g. after record_solve(...)
    sync_profile()                   # once per run, at the END of the page: loads and saves

The browser keeps a random id, the nickname and the event list (see sitt.progress), so progress
survives reloads. It is lost only in another browser, a private window, or when the browser data is
cleared. A shared database (leaderboard, progress on any device) can replace this module later
without changing the pages: they only use get_profile / set_profile.
"""

from __future__ import annotations

import uuid
from functools import lru_cache
from pathlib import Path

import streamlit as st

from sitt.progress import Profile, ProfileError, merge, profile_from_dict, profile_to_dict

_COMPONENT_DIR = Path(__file__).parent / "components"
_STATE = "_sitt_profile"
_LOADED = "_sitt_profile_loaded"


@lru_cache(maxsize=None)
def _component():
    js = (_COMPONENT_DIR / "profile_store.js").read_text(encoding="utf-8")
    return st.components.v2.component("sitt_profile_store", js=js, css="", isolate_styles=True)


def get_profile() -> Profile:
    """The profile of this session. Before the browser has answered, a temporary empty one."""
    if _STATE not in st.session_state:
        st.session_state[_STATE] = Profile(str(uuid.uuid4()))
    return st.session_state[_STATE]


def set_profile(profile: Profile) -> None:
    st.session_state[_STATE] = profile


def is_loaded() -> bool:
    return bool(st.session_state.get(_LOADED))


def sync_profile(key: str = "sitt_profile_store") -> None:
    """Render the (invisible) store: save the current profile, and load the stored one once.

    Call it at the end of every run, after the page, so changes made by the page are saved in the
    same run. When the stored profile arrives, it is merged with anything done before (rare) and the
    page is drawn again.
    """
    loaded = is_loaded()
    data = {"have": loaded, "save": profile_to_dict(get_profile()) if loaded else None}
    result = _component()(key=key, data=data, on_profile_change=lambda: None)
    raw = getattr(result, "profile", None) if result is not None else None
    if raw is not None and not loaded:
        try:
            stored = profile_from_dict(raw)
        except ProfileError:
            stored = Profile(get_profile().id)        # unreadable (e.g. edited by hand): start fresh
        set_profile(merge(stored, get_profile()) if get_profile().events else stored)
        st.session_state[_LOADED] = True
        st.rerun()
