"""The .cmsbackup file and what goes in and out of it. See docs/arch/03-backup-operator.md.

Not called `backup`: cms_core/backup.py is the page of the panel. agefile, container and seal import neither Django nor anything of the site,
so the main process of the operator may use them.
"""
