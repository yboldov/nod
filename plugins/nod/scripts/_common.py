"""Lets the scripts in scripts/ import lib/kitgit.py wherever the plugin lives."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))
