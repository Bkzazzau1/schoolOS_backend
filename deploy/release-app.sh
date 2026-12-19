#!/usr/bin/env bash
# Releases a build of the SkulGen app on the live server: the web app at app.skulgen.com
# and the APK at skulgen.com/download/, then records both releases, which blocks every
# older build of the web app and the APK (apps.releases).
#
#   bash /opt/skulgen/backend/deploy/release-app.sh BUILD VERSION APK_SHA256
#
# Expects /root/skulgen-upload-web-BUILD.tgz (build/web packed with tar -czf ... -C build/web .)
# and /root/skulgen-upload-BUILD.apk, uploaded beforehand. The previous web app stays beside the new one
# as app.old, and the previous APK and download page are kept in /root.
set -euo pipefail

NEW="$1"
VERSION="$2"
NEW_SHA="$3"
SITE=/var/www/skulgen-site
BACKEND=/opt/skulgen/backend
WEB_UP="/root/skulgen-upload-web-$NEW.tgz"
APK_UP="/root/skulgen-upload-$NEW.apk"
NEW_NAME="SkulGen-$VERSION-$NEW.apk"

[[ "$NEW" =~ ^[0-9]+$ ]] || { echo "BUILD must be a number" >&2; exit 1; }
echo "$NEW_SHA  $APK_UP" | sha256sum -c -
test -f "$WEB_UP"

OLD_APK=$(ls "$SITE"/download/SkulGen-*.apk | head -1)
OLD_NAME=$(basename "$OLD_APK")
OLD_BUILD=$(echo "$OLD_NAME" | sed -E 's/.*-([0-9]+)\.apk$/\1/')
OLD_SHA=$(sha256sum "$OLD_APK" | cut -d' ' -f1)
[ "$NEW" -gt "$OLD_BUILD" ] || { echo "Build $NEW is not newer than $OLD_BUILD" >&2; exit 1; }

# 1. The web app.
rm -rf "$SITE/app.new" && mkdir "$SITE/app.new"
tar -xzf "$WEB_UP" -C "$SITE/app.new"
test -f "$SITE/app.new/index.html"
grep -q "\"build_number\":\"$NEW\"" "$SITE/app.new/version.json"
rm -rf "$SITE/app.old" && mv "$SITE/app" "$SITE/app.old" && mv "$SITE/app.new" "$SITE/app"
chown -R nginx:nginx "$SITE/app" && chmod -R a+rX "$SITE/app"

# 2. The APK and its page, which names the version, size and fingerprint.
install -o nginx -g nginx -m 644 "$APK_UP" "$SITE/download/$NEW_NAME"
SIZE_MB=$(( ($(stat -c%s "$APK_UP") + 524288) / 1048576 ))
cp "$SITE/download/index.html" "/root/skulgen-download-index-build$OLD_BUILD.html"
sed -i -E -e "s/\(build $OLD_BUILD\)/(build $NEW)/" -e "s/Version [0-9.]+ \(build/Version $VERSION (build/" \
  -e "s/$OLD_NAME/$NEW_NAME/g" -e "s/$OLD_SHA/$NEW_SHA/" -e "s/· [0-9]+ MB ·/· $SIZE_MB MB ·/" \
  "$SITE/download/index.html"
grep -q "(build $NEW)" "$SITE/download/index.html"
grep -q "$NEW_NAME" "$SITE/download/index.html"
grep -q "$NEW_SHA" "$SITE/download/index.html"
mv "$OLD_APK" /root/
rm -f "$APK_UP" "$WEB_UP"

# 3. Last, once both can be had: older builds of each now show "Update SkulGen".
cd "$BACKEND"
sudo -u skulgen .venv/bin/python manage.py record_app_release web "$NEW" --app-version "$VERSION"
sudo -u skulgen .venv/bin/python manage.py record_app_release apk "$NEW" --app-version "$VERSION"
ls -la "$SITE/download/"
