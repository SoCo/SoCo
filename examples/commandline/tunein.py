#!/usr/bin/env python
"""
Play a selected favorite radio station from the TuneIn service on your Sonos
system, or a short clip from each favorite.

Pass an IP address as the first command-line argument. If you specify a preset
as the second argument, that radio station will be played. Otherwise a short
clip from each preset will be played.

"""

import sys
import time

from soco import SoCo

if __name__ == "__main__":

    if len(sys.argv) < 2:
        print("Please pass the IP address of a Zone Player as the first argument")
        sys.exit()

    speaker_ip = sys.argv[1]
    preset = 0
    limit = 12

    if len(sys.argv) == 3:
        preset = int(sys.argv[2]) - 1
        limit = 1

    player = SoCo(speaker_ip).group.coordinator
    stations = player.music_library.get_favorite_radio_stations(preset, limit)
    print(f"Returned {len(stations)} of {stations.total_matches} radio stations")
    for station in stations:
        print(station.title)
        player.play_uri(station)
        if len(sys.argv) == 2:
            time.sleep(10)
