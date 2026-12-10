FROM python:3.12-slim-bookworm
ARG INSTALL_MHC_ENGINE=1
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TF_CPP_MIN_LOG_LEVEL=2 MHCFLURRY_DATA_DIR=/opt/mhcflurry
WORKDIR /app/backend
RUN apt-get update && apt-get install -y --no-install-recommends mafft libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-md.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-md.txt "openmm[cuda12]" \
    && if [ "$INSTALL_MHC_ENGINE" = "1" ]; then \
         pip install --no-cache-dir tensorflow-cpu mhcflurry \
         && mhcflurry-downloads fetch models_class1_presentation; \
       elif [ "$INSTALL_MHC_ENGINE" != "0" ]; then \
         echo "INSTALL_MHC_ENGINE에는 0 또는 1만 사용할 수 있습니다." >&2; exit 2; \
       fi
ARG INSTALL_DISCOTOPE_ENGINE=1
ENV DISCOTOPE_PYTHON=/opt/discotope3-venv/bin/python \
    DISCOTOPE_REPO_DIR=/opt/discotope3 \
    TORCH_HOME=/opt/torch_cache \
    TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1
RUN if [ "$INSTALL_DISCOTOPE_ENGINE" = "1" ]; then \
      apt-get update && apt-get install -y --no-install-recommends git unzip && rm -rf /var/lib/apt/lists/* \
      && git clone --depth 1 https://github.com/Magnushhoie/DiscoTope-3.0.git /opt/discotope3 \
      && unzip -q -o /opt/discotope3/models.zip -d /opt/discotope3/ \
      && rm -rf /opt/discotope3/models.zip /opt/discotope3/.git /opt/discotope3/data /opt/discotope3/output \
      && python -m venv /opt/discotope3-venv \
      && /opt/discotope3-venv/bin/pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
      && /opt/discotope3-venv/bin/pip install --no-cache-dir \
           "torch_geometric==2.7.*" "biopython==1.86" "biotite==1.6.*" \
           "xgboost-cpu<=3.1.2" "pygam==0.12.*" "numpy<=2.4.3" \
           "pandas<=3.0.1" "joblib<=1.5.3" "scikit-learn==1.7.*" requests \
      && /opt/discotope3-venv/bin/pip install --no-cache-dir --no-deps /opt/discotope3; \
    elif [ "$INSTALL_DISCOTOPE_ENGINE" != "0" ]; then \
      echo "INSTALL_DISCOTOPE_ENGINE에는 0 또는 1만 사용할 수 있습니다." >&2; exit 2; \
    fi
COPY . .
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
