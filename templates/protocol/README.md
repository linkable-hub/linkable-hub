# TEMPLATE: new protocol skeleton

TEMPLATE: this directory is a starting point, not a working protocol. It is deliberately outside
`components/` so ESPHome never loads it.

```
cp -r templates/protocol components/<name>
cd components/<name> && mv template_frames.h <name>_frames.h && mv template.h <name>.h && mv template.cpp <name>.cpp
mkdir -p ../../tests/<name> && mv tests/template_frames_test.cpp ../../tests/<name>/<name>_frames_test.cpp
mv tests/run.sh ../../tests/<name>/run.sh && rmdir tests && cd ../..
```

Then replace every `TEMPLATE` marker and `template` identifier (`grep -rn -i template components/<name> tests/<name>`),
run `tests/<name>/run.sh`, and follow [docs/ADDING_A_PROTOCOL.md](../../docs/ADDING_A_PROTOCOL.md). Delete this README text and write
the real one (what works, verified on which lamp).
