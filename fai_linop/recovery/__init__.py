"""Backup, recovery and resume (M10, D6 hybrid rollback, D19 Smart Factory Reset).

``runs`` lists the journals, ``snapshot`` takes the pre-run filesystem snapshot, ``resume`` continues an
interrupted run from its journal, ``rollback`` undoes a run module by module from its journal and verified
per-file backups, ``reset`` is the restricted Smart Factory Reset.
"""
