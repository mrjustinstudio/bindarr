"""Moving over from LazyLibrarian, Mylar3, Kapowarr and Calibre.

Each reader (lazylibrarian.py, mylar.py, kapowarr.py, calibre.py) reads the
other app, never changes it, and fills one Snapshot (core.py). core.run()
is the one place that writes, with the same rules as the Readarr import
(services/readarr_import.py): a preview first, a backup before saving, safe
to run twice, books held from searching (search_hold = the source's name)
until the person releases them, and a list of what didn't come across.

safety.py holds the parts every reader shares: web calls that keep the key
out of addresses, logs, redirects and errors; paths from the other app's
database checked against the folder the person chose; a consistent,
integrity-checked copy of a database another program may have open; and a
read-only connection that refuses to read a table it wasn't told it may.
"""
