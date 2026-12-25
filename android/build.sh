#!/bin/sh
# Builds JuniperAI.apk with the Android SDK's own tools (no Gradle, no Android Studio).
# Needs: JDK 17+, Android SDK with platforms/android-36 and build-tools/37.0.0.
set -e
cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-$LOCALAPPDATA/Android/Sdk}"
BT="$SDK/build-tools/37.0.0"
JAR="$SDK/platforms/android-36/android.jar"
OUT=build
rm -rf "$OUT" && mkdir -p "$OUT/res" "$OUT/gen" "$OUT/classes" "$OUT/dex"
"$BT/aapt2" compile --dir res -o "$OUT/res/res.zip"
"$BT/aapt2" link -I "$JAR" --manifest AndroidManifest.xml -o "$OUT/base.apk" \
    --java "$OUT/gen" --min-sdk-version 26 --target-sdk-version 36 "$OUT/res/res.zip"
javac -nowarn --release 11 -encoding UTF-8 -cp "$JAR" -d "$OUT/classes" $(find src "$OUT/gen" -name '*.java')
"$BT/d8.bat" --release --min-api 26 --lib "$JAR" --output "$OUT/dex" $(find "$OUT/classes" -name '*.class')
cp "$OUT/base.apk" "$OUT/unsigned.apk"
(cd "$OUT/dex" && jar uf ../unsigned.apk classes.dex)
# assets go in with jar, not aapt2 -A: on Windows aapt2 stores "assets/sprites\x.png" (backslash), which Android cannot open
jar uf "$OUT/unsigned.apk" assets
"$BT/zipalign.exe" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
KS="${JUNIPER_KEYSTORE:-$HOME/.android/juniper-release.jks}"
if [ ! -f "$KS" ]; then
  mkdir -p "$(dirname "$KS")"
  keytool -genkeypair -keystore "$KS" -alias juniper -keyalg RSA -keysize 3072 -validity 10000 \
      -storepass juniper -keypass juniper -dname "CN=JuniperAI" >/dev/null 2>&1
fi
"$BT/apksigner.bat" sign --ks "$KS" --ks-pass pass:juniper --ks-key-alias juniper --out JuniperAI.apk "$OUT/aligned.apk"
"$BT/apksigner.bat" verify JuniperAI.apk
echo "Built $(pwd)/JuniperAI.apk"
