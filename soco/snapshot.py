"""Functionality to support saving and restoring the current Sonos state.

This is useful for scenarios such as when you want to switch to radio
or an announcement and then back again to what was playing previously.

Warning:
    Some sources cannot be restarted from a snapshot: cloud queues (for
    example started by Amazon Alexa), and sources controlled from outside
    Sonos, such as Spotify Connect or AirPlay (``x-sonos-vli`` URIs). If
    one of these was playing, restoring leaves playback halted unless
    the source is still selected, in which case it is resumed.

Warning:
    This class is designed to be created, used and destroyed. It is not
    designed to be reused or long lived. The init sets up defaults for
    one use.
"""

from .data_structures import playlist_track_from_queue
from .exceptions import SoCoException, SoCoSlaveException, SoCoUPnPException


class Snapshot:
    """A snapshot of the current state.

    Note:
        This does not change anything to do with the configuration
        such as which group the speaker is in, just settings that impact
        what is playing, or how it is played.

        List of sources that may be playing using root of media_uri:

        | ``x-rincon-queue``: playing from Queue
        | ``x-sonosapi-stream``: playing a stream (eg radio)
        | ``x-file-cifs``: playing file
        | ``x-rincon``: slave zone (only change volume etc. rest from
          coordinator)
    """

    def __init__(self, device, snapshot_queue=False):
        """
        Args:
            device (SoCo): The device to snapshot
            snapshot_queue (bool): Whether the queue should be snapshotted.
                Defaults to `False`.

        Warning:
            Restoring replaces a changed queue in batches of up to 16 tracks.
            If shuffle was enabled when the queue was snapshotted, the saved
            shuffled order becomes the underlying order when rebuilding the
            queue. The original unshuffled order is not preserved, and the
            speaker may generate a new shuffle order.
        """
        # The device that will be snapshotted
        self.device = device

        # The values that will be stored
        # For all zones:
        self.media_uri = None
        self.is_coordinator = False
        self.is_playing_queue = False
        self.is_playing_cloud_queue = False
        self.is_playing_external_source = False

        self.volume = None
        self.mute = None
        self.bass = None
        self.treble = None
        self.loudness = None

        # For coordinator zone playing from Queue:
        self.play_mode = None
        self.cross_fade = None
        self.playlist_position = 0
        self.track_position = None

        # For coordinator zone playing a Stream:
        self.media_metadata = None

        # For all coordinator zones
        self.transport_state = None
        # Whether play should be resumed at the end of the restore
        self._resume_playback = True

        self._queue_update_id = None
        self.queue = None
        # Only set the queue as a list if we are going to save it
        if snapshot_queue:
            self.queue = []

    def snapshot(self):
        """Record and store the current state of a device.

        Returns:
            bool: `True` if the device is a coordinator, `False` otherwise.
            Useful for determining whether playing an alert on a device
            will ungroup it.
        """
        # get if device coordinator (or slave) True (or False)
        self.is_coordinator = self.device.is_coordinator

        # Get information about the currently playing media
        media_info = self.device.avTransport.GetMediaInfo([("InstanceID", 0)])
        self.media_uri = media_info["CurrentURI"]
        # Extract source from media uri - below some media URI value examples:
        #  'x-rincon-queue:RINCON_000E5859E49601400#0'
        #       - playing a local queue (always #0 for local queue)
        #
        #  'x-rincon-queue:RINCON_000E5859E49601400#6'
        #       - playing a cloud queue (where #x changes with each queue)
        #
        #  -'x-rincon:RINCON_000E5859E49601400'
        #       - a slave player pointing to coordinator player
        #
        #  'x-sonos-vli:RINCON_000E5859E49601400:2,spotify:...'
        #       - a source controlled from outside Sonos, e.g. Spotify
        #         Connect or AirPlay

        scheme = self.media_uri.split(":")[0]
        if scheme == "x-sonos-vli":
            self.is_playing_external_source = True
        elif scheme == "x-rincon-queue":
            # The pylint error below is a false positive, see about removing it
            # in the future
            # pylint: disable=simplifiable-if-statement
            if self.media_uri.split("#")[1] == "0":
                # playing local queue
                self.is_playing_queue = True
            else:
                # playing cloud queue - started from Alexa
                self.is_playing_cloud_queue = True

        # Save the volume, mute and other sound settings
        self.volume = self.device.volume
        self.mute = self.device.mute
        self.bass = self.device.bass
        self.treble = self.device.treble
        self.loudness = self.device.loudness

        # get details required for what's playing:
        if self.is_playing_queue:
            # playing from queue - save repeat, random, cross fade, track, etc.
            self.play_mode = self.device.play_mode
            if self.is_coordinator:
                try:
                    # cross_fade is only readable on the coordinator (#621)
                    self.cross_fade = self.device.cross_fade
                except SoCoSlaveException:
                    # Coordinator status can change between the check above
                    # and the property's own check if the zone group state
                    # refreshes in between
                    pass

            # Get information about the currently playing track
            track_info = self.device.get_current_track_info()
            if track_info is not None:
                position = track_info["playlist_position"]
                if position != "":
                    # save as integer
                    self.playlist_position = int(position)
                self.track_position = track_info["position"]
        else:
            # playing from a stream - save media metadata
            self.media_metadata = media_info["CurrentURIMetaData"]

        # Work out what the playing state is - if a coordinator
        if self.is_coordinator:
            transport_info = self.device.get_current_transport_info()
            if transport_info is not None:
                self.transport_state = transport_info["current_transport_state"]

        # Save the current queue if we need to
        self._save_queue()

        # return if device is a coordinator (helps usage)
        return self.is_coordinator

    def restore(self, fade=False):
        """Restore the state of a device to that which was previously saved.

        For coordinator devices restore everything. For slave devices
        only restore volume etc., not transport info (transport info
        comes from the slave's coordinator).

        Args:
            fade (bool): Whether volume should be faded up on restore.
        """
        try:
            if self.is_coordinator:
                self._restore_coordinator()
        finally:
            self._restore_volume(fade)

        # Now everything is set, see if we need to be playing, stopped
        # or paused (only for coordinators)
        if self.is_coordinator:
            if self.transport_state == "PLAYING" and self._resume_playback:
                self.device.play()
            elif self.transport_state == "STOPPED":
                self.device.stop()

    def _pause_or_stop(self):
        """Pause playback, falling back to stopping it.

        Pausing raises UPnP error 701 (transition not available) if playback
        has stopped since the transport state was read, or if what is playing
        can't be paused. In that case, stop instead. If stopping is not
        available either, there is nothing playing that needs to be halted.
        """
        try:
            self.device.pause()
        except SoCoUPnPException as error:
            if error.error_code != "701":
                raise
            try:
                self.device.stop()
            except SoCoUPnPException as stop_error:
                if stop_error.error_code != "701":
                    raise

    def _restore_coordinator(self):
        """Do the coordinator-only part of the restore."""
        # Start by ensuring that the speaker is paused as we don't want
        # things all rolling back when we are changing them, as this could
        # include things like audio
        transport_info = self.device.get_current_transport_info()
        if transport_info is not None:
            if transport_info["current_transport_state"] == "PLAYING":
                self._pause_or_stop()

        restore_track = self.is_playing_queue and self.playlist_position
        try:
            self._restore_queue()
            if restore_track:
                # The reported position is 1-based, play_from_queue is 0-based.
                self.device.play_from_queue(self.playlist_position - 1, False)
                if self.track_position:
                    self.device.seek(self.track_position)
        finally:
            if restore_track:
                self.device.play_mode = self.play_mode

        if restore_track:
            # cross_fade is None if it could not be read during the snapshot
            if self.cross_fade is not None:
                self.device.cross_fade = self.cross_fade

        elif self.is_playing_cloud_queue or self.is_playing_external_source:
            # Was playing a cloud queue (e.g. started by Alexa) or a source
            # controlled from outside Sonos (e.g. Spotify Connect), which
            # can't be reinstated from its URI. If it is still selected, it
            # can be resumed. If something else (e.g. an alert) has replaced
            # it, playing would only repeat that, so leave playback halted.
            media_info = self.device.avTransport.GetMediaInfo([("InstanceID", 0)])
            self._resume_playback = media_info["CurrentURI"] == self.media_uri

        else:
            # was playing a stream (radio station, file, or nothing)
            # reinstate uri and meta data
            # An empty URI is meaningful: it clears a previously selected
            # resource. Skipping it leaves a verifier's test resource loaded.
            self.device.play_uri(self.media_uri, self.media_metadata, start=False)

    def _restore_volume(self, fade):
        """Reinstate volume.

        Args:
            fade (bool): Whether volume should be faded up on restore.
        """
        self.device.mute = self.mute

        # Can only change volume on device with fixed volume set to False
        # otherwise get UPnP error, so check first. Before issuing a network
        # command to check, fixed volume always has volume set to 100.
        # So only check fixed volume if volume is 100.
        if self.volume == 100:
            fixed_vol = self.device.fixed_volume
        else:
            fixed_vol = False

        # now set volume if not fixed
        if not fixed_vol:
            self.device.bass = self.bass
            self.device.treble = self.treble
            self.device.loudness = self.loudness

            if fade:
                # if fade requested in restore
                # set volume to 0 then fade up to saved volume (non blocking)
                self.device.volume = 0
                self.device.ramp_to_volume(self.volume)
            else:
                # set volume
                self.device.volume = self.volume

    def _save_queue(self):
        """Save every page from a single queue revision."""
        if self.queue is None:
            return

        start = 0
        while True:
            page = self.device.get_queue(start, 400)
            if start and page.update_id != self._queue_update_id:
                raise SoCoException("Queue changed while reading snapshot")
            self._queue_update_id = page.update_id
            if page:
                self.queue.append(page)
            start += len(page)
            if start >= page.total_matches:
                return
            if not page:
                raise SoCoException("Incomplete queue returned by speaker")

    def _restore_queue(self):
        """Leave an unchanged queue intact, otherwise rebuild it in batches."""
        if self.queue is None:
            return
        if self._queue_update_id is not None:
            if self.device.get_queue_info()["update_id"] == self._queue_update_id:
                return

        # Keep the saved track at its browsed position until the seek.
        if (
            self.is_playing_queue
            and self.playlist_position
            and self.queue
            and self.device.shuffle
        ):
            self.device.play_mode = "NORMAL"
        self.device.clear_queue()
        for page in self.queue:
            # The batch parser accepts the same metadata as saved playlists.
            self.device.add_multiple_to_queue(
                [playlist_track_from_queue(item, "SQ:0") for item in page]
            )

    def __enter__(self):
        self.snapshot()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.restore()
