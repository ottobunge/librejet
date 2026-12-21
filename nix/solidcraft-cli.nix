# Solidcraft CLI, extracted from the official AppImage (x86_64 Linux only).
#
# The headless command line tool is all this project needs; the desktop
# application is not wrapped here.  Sources and checksum come from the
# public release page of tangency-labs/solidcraft.
{
  lib,
  appimageTools,
  fetchurl,
  runCommand,
}:

let
  pname = "solidcraft";
  version = "0.58.0";
  src = fetchurl {
    url = "https://github.com/tangency-labs/solidcraft/releases/download/v${version}/solidcraft-${version}-linux-x86_64.AppImage";
    # Published in the release's SHA256SUMS.txt.
    hash = "sha256-YJBm7qAtRJB8ODy1GZ4kbvmg2TtpX6VkDDUd9leuCEo=";
  };
  extracted = appimageTools.extractType2 { inherit pname version src; };
in
runCommand "solidcraft-cli-${version}" {
  meta = {
    description = "Headless command line tool of Solidcraft";
    homepage = "https://github.com/tangency-labs/solidcraft";
    license = with lib.licenses; [
      mit
      asl20
    ];
    mainProgram = "solidcraft-cli";
    platforms = [ "x86_64-linux" ];
  };
} ''
  mkdir -p "$out/bin"
  ln -s "${extracted}/usr/bin/solidcraft-cli" "$out/bin/solidcraft-cli"
''
