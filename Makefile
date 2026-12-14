UUID := $(shell python3 -c 'import json; print(json.load(open("metadata.json"))["uuid"])')
SOURCES := metadata.json extension.js player.js tracks.js collection.js session.js \
           works.py library.py library_ui.py nutstore.py

.PHONY: pack
pack:
	glib-compile-schemas --strict schemas
	zip -q -X -FS $(UUID).shell-extension.zip $(SOURCES) schemas/*.gschema.xml schemas/gschemas.compiled
