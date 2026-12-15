FROM python:3.12-slim

WORKDIR /code

RUN useradd --create-home --uid 10001 mcpuser

COPY ./requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . ./k8s_mcp_server

ENV PYTHONPATH="/code"
ENV PORT=8080

USER mcpuser

EXPOSE 8080

CMD ["uvicorn", "k8s_mcp_server.server:app", "--host", "0.0.0.0", "--port", "8080"]
