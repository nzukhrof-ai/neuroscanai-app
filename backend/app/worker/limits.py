"""Limits for reading uploads (SECURITY.md section 8; agreed in the M3 plan review).

Module constants, so tests can lower them.
"""

MB = 1024 * 1024
GB = 1024 * MB

# Zip of a DICOM series.
MAX_ZIP_ENTRIES = 2000
MAX_UNPACKED_BYTES = 1 * GB  # also the limit for a gzip (.nii.gz)
MAX_COMPRESSION_RATIO = 100  # per zip entry, and for a gzip as a whole
# A gzip may pass that ratio as long as it unpacks to no more than this. An empty T2 (all zeros)
# packs over 200:1 and must be accepted (D181); a 1.3 MB file may unpack to this much anyway.
GZIP_ANY_RATIO_BYTES = 128 * MB

# An upload with several series: the user chooses from a list (D227).
MAX_SERIES = 50
MAX_PREVIEW_BYTES = 256 * 1024
PREVIEW_SIDE = 160

# 2D images (PNG, JPEG): checked from the header before any pixel is decoded.
MAX_IMAGE_SIDE = 8192
MAX_IMAGE_PIXELS = 40_000_000

# Volumes (NIfTI, DICOM series): checked before the voxel data is read.
MAX_VOLUME_SIDE = 1024
MAX_VOLUME_VOXELS = 160_000_000

# The child process that reads the file.
TIMEOUT_2D_SECONDS = 30
TIMEOUT_3D_SECONDS = 180
MEMORY_LIMIT_BYTES = 3 * GB  # RLIMIT_AS, Linux only (D54)
# Free memory wanted on the computer before a file is read (D255). A 240 x 240 x 155 study takes up
# to 550 MB in the child and about 300 MB in the worker; the rest is for larger scans.
READ_NEEDS_MB = 1500
