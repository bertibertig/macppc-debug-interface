# Wake-on-LAN relay for macdbg (see wolrelay.py). Run with host networking:
#   docker build -t macdbg-wol-relay tools/wol-relay
#   docker run -d --name macdbg-wol-relay --network host --restart unless-stopped \
#     -e WOL_ALLOW=00:03:93:d6:5f:ec macdbg-wol-relay
FROM python:3-alpine
COPY wolrelay.py /wolrelay.py
USER nobody
ENV WOL_PORT=9009
CMD ["python3", "-u", "/wolrelay.py"]
