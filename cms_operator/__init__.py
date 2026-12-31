"""The operator: the few jobs the site must not be able to do itself. See docs/arch/03-backup-operator.md.

The main process imports no Django: what needs the site runs in a child process (child.py) with a time and memory limit.
"""
