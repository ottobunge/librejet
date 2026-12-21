{
  description = "LibreJet: open-source inkjet printer - Solidcraft CAD, LPW-1 protocol, firmware and host software";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      lib = nixpkgs.lib;
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
      pkgsFor = system: nixpkgs.legacyPackages.${system};
      pythonFor =
        pkgs:
        pkgs.python3.withPackages (ps: with ps; [
          numpy
          pillow
          pyserial
          pyyaml
          pytest
        ]);
      # The CLI package is x86_64 only; on other systems the shell still works
      # when SOLIDCRAFT_CLI points at an installation.
      cliFor =
        pkgs:
        if pkgs.stdenv.hostPlatform.isx86_64 then pkgs.callPackage ./nix/solidcraft-cli.nix { } else null;
    in
    {
      packages = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          solidcraft-cli = cliFor pkgs;
          default = cliFor pkgs;
        }
      );

      devShells = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
          cli = cliFor pkgs;
        in
        {
          default = pkgs.mkShell {
            name = "librejet";
            packages =
              [
                (pythonFor pkgs)
                pkgs.go-task
                pkgs.git
                pkgs.cmake
                pkgs.ninja
                pkgs.gcc
                pkgs.doctest
                pkgs.pkgsCross.arm-embedded.buildPackages.gcc
                pkgs.pico-sdk
                pkgs.ghostscript
                pkgs.openscad
              ]
              ++ lib.optional (cli != null) cli;
            PICO_SDK_PATH = "${pkgs.pico-sdk}/lib/pico-sdk";
            SOLIDCRAFT_NO_DESKTOP_INTEGRATION = "1";
          };
        }
      );

      checks = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          protocol =
            pkgs.runCommand "librejet-protocol-tests"
              {
                nativeBuildInputs = [ (pythonFor pkgs) ];
              }
              ''
                cp -r ${self} src
                cd src
                python -m pytest protocol/tests tools/tests -q
                touch "$out"
              '';
        }
      );
    };
}
