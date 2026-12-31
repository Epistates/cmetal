// Both SDK library formats carry the same private bytes. Referencing these
// two symbols pulls this object out of a static archive even with dead strip.
// An app can continue to use its own __TEXT,__metallib section independently.
.section __TEXT,__mcshaders,regular
.p2align 4
.private_extern _cmetal_shader_bytes
_cmetal_shader_bytes:
.incbin "build/compiler.metallib"
Lend:

.section __TEXT,__const
.p2align 3
.private_extern _cmetal_shader_size
_cmetal_shader_size:
.quad Lend - _cmetal_shader_bytes
