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
from osgeo import gdal
from akramms import d_ifsar

root = config.HARNESS / 'prj' / 'globalsnow'

def main():


    # WRF grid (4km)
    geo_nc = config.HARNESS / 'data/waigl/wrf_era5/04km/invar/geo_em.d02.nc'
    gridW = wrfutil.wrf_info(geo_nc)

    # Hi-res grid: 5m, on WRF CRS
    resI = 10
    GT = list(gridW.geotransform)
    GT[1] = resI * np.sign(gridW.geotransform[1])       # dx
    GT[5] = resI * np.sign(gridW.geotransform[5])    # dy
    nxI = int(np.round((gridW.x1 - gridW.x0) / resI))
    nyI = int(np.round((gridW.y1 - gridW.y0) / resI))
    gridI = gisutil.RasterInfo(gridW.wkt, nxI, nyI, GT)

    # Ratio between grids
    dW_dIi = int(round(gridW.dx / gridI.dx))
    dW_dIj = int(round(gridW.dy / gridI.dy))

    # ---------- Set up tiles
    # Set up tiles
    index_region = gridW.bounding_box()
    gridD = gisutil.DomainGrid(
        gridW.wkt, index_region, (40000,40000), (4000,4000), round=False)
#    margin_iW = int(np.round(gridD.domain_margin[0] / gridW.dx))
#    margin_jW = int(np.round(gridD.domain_margin[1] / gridW.dy))
#    print('margin ', margin_jW, margin_iW)

    marginI = 2    # Two I gridcells on either side of boundary

    # ---------- Set up subsets of gridW and gridI on a tile
    for jdom in range(0,gridD.ny):
        rows = list()
        ofname = f'dem_downscale_objective_{jdom:02d}.pik.gz'
        for idom in range(0,gridD.nx):
            print(f'Tile: {idom},{jdom}')

            gridTW = gridD.sub(idom, jdom, gridW.dx, gridW.dy, margin=True)
            gridTI = gridD.sub(idom, jdom, gridI.dx, gridI.dy, margin=True)

            # Upper-left origin of tile in W indices
            tw0i = int(round((gridTW.x0 - gridW.x0) / gridW.dx))
            tw0j = gridW.ny - int(round((gridTW.y0 - gridW.y0) / gridW.dy))

#            print('tw0j tw0i ', tw0j, tw0i)

            ntwi = int(round((gridTW.x1 - gridTW.x0) / gridTW.dx))
            ntwj = int(round((gridTW.y1 - gridTW.y0) / gridTW.dy))

            # Upper-left origin of tile in I indices
            ti0i = int(round((gridTI.x0 - gridI.x0) / gridI.dx))
            ti0j = gridI.ny - int(round((gridTI.y0 - gridI.y0) / gridI.dy))
#            print('ti0 ', ti0j, ti0i)

            # Extract DEM for this tile (with margin)
            vrt_fname = d_ifsar.ifsar_vrt('DTM')

    #        ds = gdal.Open(vrt_fname)
    #        band = ds.GetRasterBand(1)
    #        nd = band.GetNoDataValue()
    #        print(nd)
    #        return

            options = gdal.WarpOptions(
                format="MEM",
                xRes=resI, yRes=resI, resampleAlg=gdal.GRA_Cubic,
                dstSRS=gridTI.wkt, outputBounds=gridTI.extent().xyxy)
            dem_ds = gdal.Warp("", vrt_fname, options=options)
            dem_nd = dem_ds.GetRasterBand(1).GetNoDataValue()
            dem = dem_ds.ReadAsArray()
            dem[dem == dem_nd] = np.nan
            dem[dem == 0] = np.nan



            #  Create a master data structure
            # Gridcells overlapping between (jW0,iW0) and (jW1,jW1) gridcells:
            # [i0:i1, j0:j1] = array
            # Columns: jWA,iWA,jWB,iWB, j0,j1,i0,i1,  DEM
            for jtw in range(0,ntwj-1):
                jW = tw0j + jtw        # Index of this W gridcell in overall gridW
                if jW < 0:
                    continue
                for itw in range(0,ntwi-1):
                    iW = tw0i + itw
                    if iW < 0:
                        continue

                    # This gridcell and the cell below
                    jj = (jW+1) * dW_dIj    # Bottom row of I cells
                    jjii = (jj-marginI, jj+marginI, iW*dW_dIj, (iW+1)*dW_dIj)
                    dix = np.s_[jjii[0]-ti0j:jjii[1]-ti0j, jjii[2]-ti0i:jjii[3]-ti0i]
                    row = (jW, iW, jW+1, iW) + jjii + (dix, dem[dix])
#                    print(row)
                    rows.append(row)


                    # This gridcell and the cell to the right
                    ii = (iW+1) * dW_dIi    # Bottom row of I cells
                    jjii = (jW*dW_dIj, (jW+1)*dW_dIj, ii-marginI, ii+marginI)
                    dix = np.s_[jjii[0]-ti0j:jjii[1]-ti0j, jjii[2]-ti0i:jjii[3]-ti0i]
                    row = (jW, iW, jW, iW+1) + jjii + (dix, dem[dix])
#                    print(row)
                    rows.append(row)


        # Done with this idom,jdom tile
        df = pd.DataFrame(rows, columns=('jWA', 'iWA', 'jWB', 'iWB', ' j0', 'j1', 'i0', 'i1', 'dix', 'dem'))
#        df.dem.map(print)
#        x = df.iloc[0].dem
#        print(x)
#        print(type(x))
#        return
        df = df[df.dem.map(lambda dem: not np.isnan(dem).all())]    # Elimiate null boundaries
        print(df)
        df.to_pickle(ofname)
    return


#    print('x0: ', gridW.x0, gridI.x0)
#    print('x1: ', gridW.x1, gridI.x1)
#    print('y0: ', gridW.y0, gridI.y0)
#    print('y1: ', gridW.y1, gridI.y1)


    # 2. Put it into a GeoDataFrame
    gdf = geopandas.GeoDataFrame(
        [{"id": 1, "name": "GWU Geography"}], geometry=[index_region], crs=gridW.wkt)
#    gdf.to_file("index_region.shp", driver="ESRI Shapefile")
    gdf.to_file("index_region.gpkg", driver="GPKG")


    # Choose a tile
#    idom,jdom = 30,30
    idom,jdom = 1,1
    gridT = gridD.sub(idom, jdom, resI, resI, margin=True)
    print(gridT.x0)
    print(gridT.y0)
    tile_j0 = jdom * np.abs(gridD.dy) - margin_jW * np.abs(gridW.dy)     # Origin of tile in jW space (with margin)
    tile_i0 = idom * np.abs(gridD.dx) - margin_iW * np.abs(gridW.dx)     # Origin of tile in iW space

    # -------------------------------------------------------

    # Extract DEM for this tile (with margin)
    vrt_fname = d_ifsar.ifsar_vrt('DTM')
    options = gdal.WarpOptions(
        format="MEM",
        xRes=resI, yRes=resI, resampleAlg=gdal.GRA_Cubic,
        dstSRS=gridW.wkt, outputBounds=gridT.extent().xyxy)
#        dstSRS=gridT.wkt, outputBounds=gridT.extent().xyxy)

    print('vrt_fname ', vrt_fname)
    dem_ds = gdal.Warp("", vrt_fname, options=options)
    dem = dem_ds.ReadAsArray()
    print(dem)
    print(dem.shape)
    print(gridD.dy)
    return

    # Blank out non-edge cells
    if True:
        dem2 = np.zeros(dem.shape)
#        dW = 400    # Ratio between gridW and gridI
        dWx = gridW.dx / gridI.dx
        dWy = gridW.dy / gridI.dy
        for j in range(0,10):
            for i in range(0,10):
                dem2[j*dWy+2:(j+1)*dWy-2, i*dWx+2:(i+1)*dWx-2] = -10000
                print(j*dWy+2, (j+1)*dWy-2, i*dWx+2, (i+1)*dWx-2)
        dem = dem2

    gdalutil.write_raster('x.tif', gridT, dem, -10000)


    #  Create a master data structure
    # Gridcells overlapping between (jW0,iW0) and (jW1,jW1) gridcells:
    # [i0:i1, j0:j1] = array
    # Columns: jW0,iW0,jW1,iW1, i0,i1,j0,j1,  DEM
    rows = list()
    for jW0 in range(gridW.ny):
        for iW0 in range(gridW.nx):
#            i0 = idom * 
            pass







    return

#    gdalutil.write_raster('x.tif', gridT, dem_ds





    dem_fname = root / 'dem' / 'dem_{idom:03d}_{jdom:03d}'
    if os.path.exists(dem_fname):
        os.remove(dem_fname)
    if True:
        os.makedirs(dem_fname.parents[0], exist_ok=True)
        d_ifsar.extract('DTM', gridT.bounding_box(), dem_fname, resample_algo='cubic')
    gridT1,dem,dem_nd = gdalutil.read_raster(dem_fname)
    dem[dem == dem_nd] = np.nan

    non_nan_count = dem.size - np.count_nonzero(np.isnan(dem))

    print(gridT)
    print(gridT1)

    print(dem)
    print(non_nan_count)



def main_obsolete():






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
