"""Gaming (M8b, brief phase 8): GPU drivers, gaming applications, GameMode — independent of any desktop (D12).

``drivers.py`` (``gaming.drivers``) plans the GPU driver steps through one provider per distro (``arch.py``,
``apt.py`` for Debian + Ubuntu, ``fedora.py``), the ``nvidia_drm.modeset`` check (``modeset.py``) and the
compatibility report (``report.py``). ``gaming.py`` (``gaming.setup``) installs the chosen gaming applications and
sets up GameMode. Shared pieces live in ``base.py``.
"""
