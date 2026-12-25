# ArqBoom Bonsai 3D Floor Viewer

*[Português](README.pt-BR.md)*

Add-on for [Blender](https://www.blender.org/) with [Bonsai](https://bonsaibim.org/). It creates one 3D tab per storey of the open IFC project, without the ceiling and the storeys above, plus one tab with the whole project. It also isolates each room.

![One tab per storey, at the top of the window](docs/floor-view.png)

There is a single model, so an edit in one tab shows in all of them. Nothing is written to the IFC file.

## Install

You need Blender 5.1 or later, with Bonsai installed.

**With updates from inside Blender (recommended):**

1. In **Edit > Preferences > Get Extensions > Repositories**, click **+ > Add Remote Repository**.
2. Paste the address below and tick **Check for Updates on Startup**.
3. Search for "ArqBoom" and click **Install**.

```
https://raw.githubusercontent.com/danielcarli/ArqBoom-Extensions/main/index.json
```

**From a file:** download [`arqboom_floor_viewer-1.3.1.zip`](dist/arqboom_floor_viewer-1.3.1.zip) (**Download raw file**), do not unzip it, and drag it into the Blender window. Uninstall this copy before you switch to the address above, because two copies of an add-on clash.

## Use

1. Open a project with **File > Open IFC Project**.
2. At the top of the 3D viewport, click **Floors > Create Floor Views**.
3. Wait a few seconds and click the tabs at the top of the window.

To see a single room, open the **Rooms** menu, beside **Floors**, and click its name. It opens in the tab of its storey. **Back to Floor**, in the same place, brings the whole storey back.

![An isolated room](docs/room-view.png)

### Isometric view of a room

In **Rooms > Isometric View**, click the room. It shows as an isometric cutaway, without the ceiling and the two walls in front, with the cuts filled in dark grey, as on a drawing sheet.

![A room in isometric view](docs/isometric-view.png)

- **Turn** shows the room from the next corner. The first corner is chosen from the side of the door and the position of the furniture.
- **Isometric** turns the cut of the open room on and off.
- The cut is only visual: the pieces stay whole and editable. After you move a wall, use **Floors > Update This View** so the cut follows it.

### Show and hide

A floor shows everything that passes through it, such as a chimney that starts on the storey below, cut at the level of the storey above. To take something out of the way, use **Visibility**, in the same header:

![The Visibility panel](docs/visibility.png)

- Click a category (walls, furniture, pipes and ducts...) to hide it, and click again to show it.
- To hide only some pieces, select them and click **Hide Selected Pieces**, or right-click them in the viewport.
- **Ceilings and coves** start hidden in the floor view. Turn them on in the same list.
- **Show Everything Again** brings back what you hid.

Each floor and each room keeps its own choice. Hiding is only visual: it changes nothing in the IFC file, and the choice is lost with the tabs when you open the project again.

A new piece joins the tab of its storey by itself. If something looks out of place, use **Floors > Update This View**.

The tabs are not saved in the IFC file. When you open the project again, create the views again.

The menus are in English or Portuguese, following the language of Blender.

## For good results

- Assign each element to its storey (`IfcBuildingStorey`).
- Class ceilings as `IfcCovering` of type `CEILING`, and roofs as `IfcRoof` or `IfcSlab` of type `ROOF`. A ceiling modelled as an ordinary slab stays visible and blocks the view.
- Each room needs an `IfcSpace` with a volume, inside its storey. Without that, the **Rooms** menu is empty and says so.
- In the normal view, the walls and floor of a room show whole, even where they run on into the next room.

## Limits

- The isometric view shows what is modelled: tile joints only show if they are part of the piece. Of the ceiling, only the coves along the two far walls show.
- The cuts show in the **Solid** and **Wireframe** displays of Blender. In **Material Preview** and **Rendered** the view opens too, but what runs on into other storeys, such as an outer wall, shows in full height.
- Blender allows 16 isolated views at a time. In a taller building the upper storeys get no tab, and the add-on says so.
- Tested on Blender 5.3.1 with Bonsai 0.9.0 on Linux, with IFC4 and IFC2X3 files.

## Safety and speed

The add-on uses no network, reads and writes no files, asks Blender for no permissions and does not change the IFC project. For each version, a set of tests checks that, and also:

- opens damaged projects (odd names, missing data, rooms without a volume, storeys in a loop);
- interrupts the work halfway (closing the window, deleting tabs, opening another project, undoing, disabling the add-on);
- measures the time on a project of 5,000 pieces.

Even so, save your project before trying any new add-on.

## Development

With Bonsai and the add-on installed:

```sh
blender -b --command extension build --source-dir arqboom_floor_viewer --output-dir dist
python3 tests/run_tests.py --blender blender --zip dist/arqboom_floor_viewer-1.3.1.zip
```

## Licence

[GPL-3.0-or-later](LICENSE), the same as Bonsai. This is an independent project, not affiliated with Bonsai, IfcOpenShell or the Blender Foundation.
