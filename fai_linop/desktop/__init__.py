"""Desktop adapters (D8, D12, D18, D24, D34g, D35; ARCHITECTURE §10).

M6a: ``gnome.py`` (primary, complete: configs/gno.conf through ``dconf load``) and ``hyprland.py`` (optional,
FAI_LinOP's own configs/hypr files only, D24). M6b adds KDE / XFCE / generic instructions and the portable shortcut
model next to them. Every adapter applies the owner's NATIVE files byte-identical except for the D18 substitutions;
anything a file needs that this distribution lacks is reported through the D35 resolver, never patched into the file.
Gaming, terminal, shell and security modules never import this package (D12).
"""
