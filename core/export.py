"""Mesh export to Wavefront OBJ."""


def write_obj(path, verts, tris, name="mesh"):
    # one line, printable characters only; an empty name would give an invalid "o" line
    name = " ".join("".join(ch for ch in str(name) if ch.isprintable() or ch.isspace()).split()) or "mesh"
    with open(path, "w", newline="\n", encoding="utf-8") as fh:
        fh.write("# Implicit Modeller export\no %s\n" % name)
        for x, y, z in verts:
            fh.write("v %.4f %.4f %.4f\n" % (x, y, z))
        for a, b, c in tris:
            fh.write("f %d %d %d\n" % (a + 1, b + 1, c + 1))
