FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt requirements-cache.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-cache.txt && useradd --uid 10001 --create-home guildsync && mkdir /data && chown guildsync:guildsync /data
COPY qa_login.py qa_log_feed.py database.py postgres_schema.py env_compat.py VERSION release_version.py app.py gunicorn.conf.py armory_refresh.py bnet_auth.py blizzard_config.py bnet_portal.py armory_ui.py battlenet.py armory_v2.py character_history.py armory.py security.py privacy.py portal.py wow_assets.py characters.py discord_support.py raid_signup.py raid_board_updates.py raid_series.py raid_main_context.py raid_plan.py diagnostics.py wishlist.py discord_oauth.py warcraft_logs.py discord_bot.py discord_visuals.py discord_nickname_sync.py discord_rank_sync.py discord_dm_reminders.py ./
COPY guild_rank_names.py rank_permissions.py rank_activation.py worker_jobs.py worker_service.py public_catalog_cache.py ./
COPY dashboard_layout.py dashboard_characters.py quest_tracker.py theme_config.py localization.py recipe_assets.py recipe_activity.py recipe_endgame_catalog.json local_assets.py translations.json ./
COPY migrations ./migrations
COPY auctionhouse ./auctionhouse
COPY templates ./templates
COPY static ./static
# Revision is a build-time assertion, not an activation flag. A legacy or
# unlabelled build must never be reported as a verified Git revision.
ARG GUILDWATCH_BUILD_REVISION=unknown
RUN if [ "$GUILDWATCH_BUILD_REVISION" != unknown ]; then \
        test "${#GUILDWATCH_BUILD_REVISION}" -eq 40 || exit 1; \
        case "$GUILDWATCH_BUILD_REVISION" in *[!0123456789abcdef]*) exit 1;; esac; \
    fi
LABEL org.opencontainers.image.source="https://github.com/Motrish/Guildwatch" \
      org.opencontainers.image.revision="$GUILDWATCH_BUILD_REVISION"
ENV PYTHONDONTWRITEBYTECODE=1
USER guildsync
EXPOSE 8080
CMD ["gunicorn","--no-control-socket","--worker-tmp-dir","/tmp","--bind","0.0.0.0:8080","--workers","2","app:app"]
