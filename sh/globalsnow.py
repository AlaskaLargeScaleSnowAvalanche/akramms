import os
import numpy as np
import pyproj
import pandas as pd
import geopandas
from akramms import config
import akramms.experiment.aksc5c as expmod
from uafgi.util import wrfutil,gisutil,gdalutil
import flopy.discretization.structuredgrid
import flopy.utils.gridintersect
import shapely.ops

root = config.HARNESS / 'prj' / 'globalsnow'

def main():
    # Grid of 30km tiles
    gridD = expmod.gridD
    idom,jdom = (113,45)    # Juneau
    # Get a tile
    gridI0 = gridD.sub(idom, jdom, expmod.resolution, expmod.resolution, margin=True)



    # Outline of the tile... in gridI.wkt CRS
    tile_poly_I = gridD.poly(idom,jdom, margin=True)
    gdfI = geopandas.GeoDataFrame(geometry=[tile_poly_I], crs=gridI0.wkt)


    # Extract DEM for this tile (with margin)
    dem_fname = root / 'dem' / 'dem_{idom:03d}_{jdom:03d}'
    if os.path.exists(dem_fname):
        os.remove(dem_fname)
    if True:
        os.makedirs(dem_fname.parents[0], exist_ok=True)
        expmod.extract_dem(tile_poly_I, dem_fname, resolution=10)
    gridI,dem,_ = gdalutil.read_raster(dem_fname)



    # WRF grid (4km)
    geo_nc = config.HARNESS / 'data/waigl/wrf_era5/04km/invar/geo_em.d02.nc'
    gridW = wrfutil.wrf_info(geo_nc)
#    print(gridW.wkt)
#    return

#    gdfW = gdfI.to_crs(gridW.wkt)    # Reproject
#    print(gdfI)
#    print(gdfW)
#    return


    delr = np.abs(gridW.dx) * np.ones(gridW.nx, dtype=float)    # Column spacing along row
    delc = np.abs(gridW.dy) * np.ones(gridW.ny, dtype=float)    # Row spacing along column

    #  ---------------------- Convert grid to flopy format
    GT = gridW.geotransform
    if GT[5] < 0:    # North-up is default for flopy
        yoff = GT[3] - GT[5]*gridW.ny
        north_up = True
    else:
        yoff = GT[3]
        north_up = False    # Flopy does not support directly; we will have to flipup() the data
    fpgridW = flopy.discretization.structuredgrid.StructuredGrid(
        delc=delc, delr=delr,
        top=np.ones(gridW.shape),
        botm=np.zeros(gridW.shape).reshape((1,) + gridW.shape),
#        xoff=GT[0], yoff=yoff,
        xoff=GT[0], yoff=gridW.y1,
        angrot=0)
    # --------------------------------------
    print('W: x0 x1 ', gridW.x0, gridW.x1)
    print('W ', GT)
    print('Wnx ', gridW.nx, gridW.ny)
    print('W: y0 y1 ', gridW.y0, gridW.y1)
    print('gridW ', gridW)

    trans = pyproj.Transformer.from_crs(gridI.wkt, gridW.wkt)#, always_xy=True)


#    print(fpgridW.get_cell_vertices(0,0))
#    print(GT[0], GT[3])
#    return

    # Convert to gridW.wkt CRS... don't bother densifying the polygon
    tile_poly_W = shapely.ops.transform(trans.transform, tile_poly_I)

    print('tile_poly_I ', tile_poly_I)
    print('tile_poly_W ', tile_poly_W)
    res = flopy.utils.gridintersect.GridIntersect(fpgridW).intersect(tile_poly_W, geo_dataframe=True)
    print(res)
    return



    # Set up additional info vars
    # yi,xi: (y,x) coordinate of 10m cell center in gridI space
    # yw,xw: (y,x) coordinate of 10m cell center in gridW space
    # jwrf,iwrf: (j,i) cell in gridW that each gridcell in gridI belongs to

    # Get coordinates in gridW of every 10m gridcell
    jj,ii = np.indices(gridI.shape)
    jj = gridI.shape[0] - jj    # Convert to north-up
    xi,yi = gridI.to_xy(ii, jj, center=True)
#    trans = pyproj.Transformer.from_crs(gridI.wkt, gridW.wkt, always_xy=True)
    xw,yw = trans.transform(xi,yi)

    # Find WRF gridcells that intersect with the tile (in gridI coordinates)




    print(xw)
    print(yw)

    return    






    print(dem.shape)
    print(gridI)

    print(gridD.poly(0,0))
    print(gridD.poly(113,26))

main()
