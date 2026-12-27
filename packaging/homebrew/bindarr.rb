# Homebrew formula for Bindarr.
#
# Lives in this repo so the release pipeline can rewrite the URL + SHA on
# every tag and emit an updated copy as a release asset. Drop this file
# into a `homebrew-tap` repo (or `brew install --build-from-source ./bindarr.rb`
# directly) to install.
#
# Install:
#   brew tap mrjustinstudio/tap
#   brew install bindarr
#   brew services start bindarr        # daemon under launchd
#
# Data lives in #{var}/bindarr by default. Override with BINDARR_DATA_DIR.

class Bindarr < Formula
  include Language::Python::Virtualenv

  desc "*arr-style manager for ebooks, audiobooks, comics, and magazines"
  homepage "https://github.com/mrjustinstudio/bindarr"
  url "https://github.com/mrjustinstudio/bindarr/releases/download/v0.7.0/bindarr-0.7.0.tar.gz"
  sha256 "0000000000000000000000000000000000000000000000000000000000000000"
  license "GPL-3.0-or-later"

  depends_on "python@3.14"

  def install
    venv = virtualenv_create(libexec, "python3.14")
    # Bindarr's deps resolve via pip from PyPI — no `resource` blocks
    # because we ship the prebuilt frontend inside the sdist and depend
    # only on standard packages.
    system libexec/"bin/pip", "install", *std_pip_args(prefix: false), "."
    bin.install_symlink libexec/"bin/bindarr"
  end

  service do
    run [opt_bin/"bindarr"]
    keep_alive true
    log_path var/"log/bindarr/stdout.log"
    error_log_path var/"log/bindarr/stderr.log"
    working_dir var/"bindarr"
    environment_variables BINDARR_DATA_DIR: var/"bindarr"
  end

  test do
    # Smoke: entry point launches and binds the port long enough for a
    # health probe.
    require "open3"
    ENV["BINDARR_DATA_DIR"] = testpath
    pid = spawn(bin/"bindarr")
    sleep 5
    output = shell_output("curl -s http://127.0.0.1:8000/api/system/status || true")
    Process.kill("TERM", pid)
    Process.wait(pid)
    assert_match(/version|status/i, output)
  end
end
