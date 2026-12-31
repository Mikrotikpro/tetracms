# Third-party parts

## Inside this repository
| Part | Where | License |
| --- | --- | --- |
| TinyMCE 8.12.0, © Ephox Corporation DBA Tiny Technologies, Inc. | `static/vendor/tinymce/` | GPL-2.0-or-later (see its `license.md`) |
| DOMPurify 3.5.0, © Cure53 and other contributors | inside `static/vendor/tinymce/tinymce.min.js` | Apache-2.0 OR MPL-2.0; used here under Apache-2.0 (`Apache-2.0.txt`) |
| Rubik font, © 2015 The Rubik Project Authors | `static/fonts/rubik*` | SIL OFL 1.1 |
| Alexandria font, © 2022 The Alexandria Project Authors | `static/fonts/alex*` | SIL OFL 1.1 |
| Estedad font, © 2026 The Estedad Project Authors | `static/fonts/num*` | SIL OFL 1.1 |
| JetBrains Mono font, © 2020 The JetBrains Mono Project Authors | `static/fonts/jbm.woff2` | SIL OFL 1.1 |

The TinyMCE files are the minified ones of the release, unchanged. Source: <https://github.com/tinymce/tinymce/tree/8.12.0>;
source of DOMPurify: <https://github.com/cure53/DOMPurify/tree/3.5.0>.

The font files are cut down to the characters in use. The license text is in `OFL.txt`.

## Installed while the images are built (not part of this repository)
| Package | License |
| --- | --- |
| Django, asgiref, sqlparse | BSD-3-Clause |
| argon2-cffi, argon2-cffi-bindings, cffi, nh3, gunicorn | MIT |
| pycparser, segno | BSD-3-Clause |
| Pillow | MIT-CMU |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| psycopg | LGPL-3.0-only |

Container images: Python (PSF), PostgreSQL (PostgreSQL License), nginx (BSD-2-Clause), Caddy (Apache-2.0).
