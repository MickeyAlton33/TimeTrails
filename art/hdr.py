import numpy as np


def make_lut(pq=False, full_range=False, destination="display.cube"):
    # Inverse BT.2100 HLG OETF, BT.2020 to sRGB primaries, highlight knee to display white
    a = 0.17883277
    b = 1 - 4 * a
    c = 0.5 - a * np.log(4 * a)
    ramp = np.linspace(0, 1, 49)
    rgb = np.stack(np.meshgrid(ramp, ramp, ramp, indexing="ij"), -1).reshape(-1, 3)[
        :, ::-1
    ]
    if pq:
        # Inverse ST 2084. Use a 1000 nit reference and compress brighter highlights below.
        x = rgb ** (32 / 2523)
        linear = 10 * (
            np.maximum(x - 3424 / 4096, 0) / (2413 / 128 - (2392 / 128) * x)
        ) ** (16384 / 2610)
    else:
        linear = np.where(rgb <= 0.5, rgb**2 / 3, (np.exp((rgb - c) / a) + b) / 12)
    Y = linear @ [0.2627, 0.678, 0.0593]
    col = (
        linear
        @ np.array(
            [
                [1.6605, -0.5876, -0.0728],
                [-0.1246, 1.1329, -0.0083],
                [-0.0182, -0.1006, 1.1187],
            ]
        ).T
    )
    L = (Y if pq else Y**1.12) * 4.55
    white = 45.5 if pq else 4.55
    tone = L * (1 + L / white**2) / (1 + L)
    col = col * (tone / np.maximum(1e-8, Y))[:, None]
    mx = col.max(-1)
    w = np.minimum(1, (1 - tone) / np.maximum(mx - tone, 1e-7))
    lin = np.clip(tone[:, None] + (col - tone[:, None]) * w[:, None], 0, 1)
    np.savetxt(
        destination,
        np.where(lin < 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055),
        fmt="%.7f",
        header="LUT_3D_SIZE 49",
        comments="",
    )
    source_range = "full" if full_range else "limited"
    filters = f"scale=in_color_matrix=bt2020:in_range={source_range}:out_range=full,format=gbrp10le,lut3d=file=display.cube,scale=out_color_matrix=bt601:out_range=full,format=yuvj444p"
    return filters
