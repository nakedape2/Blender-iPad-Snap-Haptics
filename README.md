# Blender-iPad-Snap-Haptics
Apple Pencil Pro haptic feedback for Blender on iPad

# Blender-iPad-Snap-Haptics

## About

I asked ChatGPT AI to create this add-on to enable haptic feedback on Apple Pencils that support haptics in the following Blender app for iPad:

https://github.com/arshlevon/-S-

I don't know how to code, so I asked AI to make this. I don't know whether this is a properly made add-on, but it works well for me.

I am using an iPad Air M3.

I asked AI to make haptic feedback work with all operations that use snapping, such as moving and scaling vertices.

## Installation

1. Download `Snap_Haptic_Probe_v0.5.zip` from this repository.
2. Open Blender on your iPad.
3. Go to Preferences → Add-ons → Install from Disk.
4. Select the downloaded ZIP file without extracting it.
5. Enable Snap Haptic Probe.

## How to Use

1. Open the Haptic panel.
2. Press **Start Live Snap Haptics**.
3. Enable snapping using the magnet icon.
4. Select **Increment** as the snapping mode.
5. Enable Move, Rotate, and Scale under the Affect settings.
6. Use the modeling tools and gizmos as usual.

To disable haptic feedback, press the stop button in the Haptic panel.

## Supported Operations

- Move
- Scale
- Rotate
- Extrude
- Edge Slide
- Vertex Slide
- Loop Cut and Slide
- Bevel (experimental)
- Shrink/Fatten (experimental)
- Shear (experimental)

## Performance

The add-on was designed to minimize performance overhead.

- No continuous mesh coordinate scanning while idle.
- Monitors a limited number of vertices during transformations.
- Limits the frequency of haptic feedback.
- Does not modify existing meshes, keymaps, or snapping settings.

## Compatibility

- Blender for iPad (-=S=-)
- iPad Air M3 (tested)
- Apple Pencil with haptic feedback support

Compatibility with other devices has not been tested.

This is an experimental add-on. Please save your work before testing it.

## Credits

Created with ChatGPT AI.

Special thanks to the developer of -=S=- for bringing Blender to the iPad.
