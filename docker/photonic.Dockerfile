FROM python:3.12-slim-bookworm
RUN apt-get update -qq && apt-cache search meep && apt-get install -y --no-install-recommends python3-meep python3-matplotlib python3-h5py && rm -rf /var/lib/apt/lists/*
RUN /usr/bin/python3 -c 'import meep as mp;print(mp.__version__)'
RUN pip install --no-cache-dir uv==0.9.26 && uv pip install --system --no-cache 'gdsfactory==9.51.0' 'sax==0.18.2' 'jsondiff==2.2.1' 'pytz==2026.6' && uv pip install --system --no-cache --no-deps ubcpdk==3.3.5
ENV USER=designer HOME=/tmp OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 JAX_PLATFORMS=cpu
USER 1000:1000
RUN python -c "import gdsfactory as gf, sax, ubcpdk; ubcpdk.PDK.activate(); print(gf.__version__,sax.__version__)"
