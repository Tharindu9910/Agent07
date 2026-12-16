"""Code shared by every service: auth, HTTP handling, rate limits, OTP and outbound calls.

Cloud Functions deploy one folder at a time, so scripts/package.sh copies this
package into each service bundle instead of installing it from an index.
"""
