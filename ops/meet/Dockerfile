FROM --platform=linux/amd64 syscoin-studio-attendee:edcbb5e AS reviewed
USER root
RUN rm -rf /attendee/.git /attendee/google-chrome-stable_*_amd64.deb && test ! -e /attendee/.env && test ! -e /attendee/.git
FROM scratch
COPY --from=reviewed / /
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin project=attendee cwd=/attendee
WORKDIR /attendee
USER app
ENTRYPOINT ["/tini","--","/usr/local/bin/entrypoint.sh"]
CMD ["bash"]
