"""Mesh export to Wavefront OBJ."""


def write_obj(path, verts, tris, name="mesh"):
    with open(path, "w", newline="\n", encoding="utf-8") as fh:
        fh.write("# Implicit Modeller export\no %s\n" % " ".join(str(name).split()))
        for x, y, z in verts:
            fh.write("v %.4f %.4f %.4f\n" % (x, y, z))
        for a, b, c in tris:
            fh.write("f %d %d %d\n" % (a + 1, b + 1, c + 1))
