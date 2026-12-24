import subprocess,itertools
import os,pathlib,shutil,functools,sys,glob
import netCDF4
import numpy as np
import pandas as pd
import rtree,math
from osgeo import gdalconst,gdal
from uafgi.util import wrfutil,gdalutil,gisutil,lapseutil,filterutil
from akramms import config,process_tree
from akramms.util import paramutil,harnutil,arcgisutil
from uafgi.util import make
from akramms import params
import scipy.ndimage, scipy.interpolate
import gridfill
from akramms import d_ifsar
import shapely,pyproj

"""Rules to prepare the snow field for direct use in determining snow depth for PRAs."""


# --------------------------------------------------------------------------
def snowfile_vrt(expmod, combos):
    """Dynamically creates a virtual mosaic .vrt that encompasses AT LEAST the snowfiles given here.
    snowfile_args_vrt:
        Tuple containing args for snowfile() function above (not including idom,jdom)
    snowfiles:
        Specific snowfiles we want to make sure are in the VRT file.
        The VRT file will ONLY be regenerated if one of the snowfiles is newer
    """

    snowfile_argss = sorted(set(expmod.combo_to_snowfile_args(combo) for combo in combos))
#    print('expmod ', expmod)
#    print('expmod.snowfile ', expmod.snowfile)
#    print('xxxargs ', snowfile_argss[0])
#    print('xxxargs2 ', expmod.combo_to_snowfile_args(combos[0]))

    snowfiles = [expmod.snowfile(*x) for x in snowfile_argss]
    assert all(x[:-2] == snowfile_argss[0][:-2] for x in snowfile_argss)
    snowfile_glob = expmod.snowfile(*(snowfile_argss[0][:-2] + ('*','*')))

    snowdir_publish = snowfile_glob.parents[2] / 'publish' / snowfile_glob.parts[-2]
#    ofname = snowfile_glob.parents[0] / (snowfile_glob.parts[-1][:-8] + '.vrt')  # _*_*.tif -> .vrt
    ofname = snowdir_publish / (snowfile_glob.parts[-1][:-8] + '.vrt')  # _*_*.tif -> .vrt

    #print(snowfiles)
    #print(snowdir_publish)
    #print(snowfile_glob)
    #print(ofname)

    # Decide whether we need to regenerate the .vrt file
    if not os.path.exists(ofname):
        regen = True
    else:
        ofname_mtime = os.path.getmtime(ofname)
        snowfile_mtime = max(os.path.getmtime(x) for x in snowfiles)
        regen = (snowfile_mtime >= ofname_mtime)

    if regen:
        cmd = ['gdalbuildvrt']

        # No (known) need for -allow_projection_difference in this case.
        # Tiles use the same projection, but named differently
        # Error received: expected NAD83 / Alaska Albers, got NAD_1983_CORS96_Alaska_Albers
        # Eg: ifsar/CELL_391/N5430W13200P/DTM_N5430W13200P.tif
        # cmd.append('-allow_projection_difference')

        # Include ALL appropriate snowfiles in the VRT, not just the
        # snowfile(s) needed for now.
        cmd.append(ofname)
        print('snowfile_glob: ', snowfile_glob)
        cmd += [os.path.relpath(x, snowdir_publish) for x in sorted(glob.glob(str(snowfile_glob)))]
        cmd = [str(x) for x in cmd]
        print(f'** Regenerating {ofname}')
#        print(cmd)
#        sys.exit(0)
        os.makedirs(snowdir_publish, exist_ok=True)
        subprocess.run(cmd, cwd=snowdir_publish, check=True)

    return ofname


# --------------------------------------------------------------------------
def extract_snow(snowfile_vrt, poly, ofname, sanity_check=True):
    """Extracts a sub-raster from a snowfile_vrt virtual raster file
    poly:
        A rectangle
    ofname:
        Output raster filename
    """
    xx,yy = poly.exterior.coords.xy

    x0,x1,y0,y1 = gdalutil.positive_rectangle(xx[0], xx[2], yy[0], yy[2])

    cmd = ['gdal_translate']
    # https://gis.stackexchange.com/questions/1104/should-gdal-be-set-to-produce-geotiff-files-with-compression-which-algorithm-sh
    cmd += ['-co', 'COMPRESS=DEFLATE']
    cmd += ['-co', 'TFW=YES']   # https://gis.stackexchange.com/questions/271995/how-to-get-gdal-translate-to-create-world-file-for-geotiff
#    if sanity_check:
#        cmd += ['-eco']    # Error when completely outside (SANITY CHECK)

    cmd.append('-projwin')
    # -projwin <ulx> <uly> <lrx> <lry>
    # Therefore, y1<y0 in typical projection, where y increases as you go northward.
    cmd += [str(n) for n in (x0,y1,x1,y0)]

    cmd += [str(snowfile_vrt), str(ofname)]
    print('extract_snow: ', ' '.join(cmd))

    os.makedirs(os.path.split(ofname)[0], exist_ok=True)
    subprocess.run(cmd, check=True)

# ------------------------------------------------------------------
def read_wrfdem(geo_nc):
    # Get the DEM
    gridW,wrfdemW,wrfdemW_nd = wrfutil.read(geo_nc, 'HGT_M', geo_nc)
    wrfdemW = wrfdemW[0,:,:]    # Eliminate zombie dimension

    # Standardize no North-Up as with all our other data files and tiff
#    print('wrfdemW shape ', wrfdemW.shape)
    if gridW.dy > 0:
        wrfdemW = np.flipud(wrfdemW)
        gridW = gridW.flipud()

    return gridW, wrfdemW, wrfdemW_nd

functools.lru_cache()
def r_distance_from_coast(wrf_geo_nc, ofname):
    """Computes the distance of every WRF gridcell from the coast
    wrf_geo_nc:
        The WRF geometry file.
    ofname:
        Output filename to produce
    """

    def action(tdir):
        # wrf-format files
        #sx3_dir = config.roots.syspath('{DATA}/lader/sx3')
        #wrf_geo_nc = os.path.join(sx3_dir, 'geo_southeast.nc')

        gridA,wrfdemA,wrfdemA_nodata = read_wrfdem(wrf_geo_nc)

#        gridA = wrfutil.wrf_info(wrf_geo_nc)
#        wrfdemA,wrfdemA_nodata = wrfutil.read_raw(wrf_geo_nc, 'HGT_M')    # North-up
#        wrfdemA = wrfdemA[0,:,:]    # (y,x)

        # Turn ocean gridcells with little islands into pure ocean
        wrfdemA[np.abs(wrfdemA) < 10] = 0
        wrfdemA1 = wrfdemA.reshape(-1)


        # Get index and bounding box of each ocean gridcell
        ocean_ix1 = np.where(wrfdemA1 == 0)[0]
        ocean_ixs = np.where(wrfdemA == 0)

        centersy = gridA.centersy[ocean_ixs[0]]
        lowy  = centersy - 0.5*gridA.dy
        highy = centersy + 0.5*gridA.dy

        centersx = gridA.centersx[ocean_ixs[1]]
        lowx  = centersx - 0.5*gridA.dx
        highx = centersx + 0.5*gridA.dx

        # Make an rtree of it
        print('Assembling the rtree...')
        ocean_idx = rtree.index.Index()
#        for ix, lx,hx,ly,hy in zip(ocean_ix1, lowx, highx, lowy, highy):
#            ocean_idx.insert(ix, (ly,lx,hy,hx))
        for ix,cx,cy in zip(ocean_ix1, centersx, centersy):
            ocean_idx.insert(ix, (cy,cx,cy,cx))
        print('Done!')

        # Find index of nearest ocean gridcell(s) to all non-cean gridcells
        land_ixs = np.where(wrfdemA1 != 0)[0]
        jjs,iis = np.where(wrfdemA != 0)
        xs,ys = gridA.to_xy(iis, jjs, center=True)

        #hdy = 0.5*gridA.dy
        #hdx = 0.5*gridA.dx
        bounds = [0]
        source_ixs = list()
        source_xs = list()
        source_ys = list()
        nearest_ixs = list()
        for ix,y,x in zip(land_ixs,ys,xs):
#            results = list(ocean_idx.nearest((y-hdy, x-hdx, y+hdy, x+hdx), num_results=1))
            # Find 30 nearest ocean gridcells to the current gridcell
            results = list(ocean_idx.nearest((y,x,y,x), num_results=30))
            source_ixs += [ix]*len(results)
            nearest_ixs += results
            source_ys += [y]*len(results)
            source_xs += [x]*len(results)
            bounds.append(len(nearest_ixs))

        # Convert 1D indices to x,y
        nearest_js, nearest_is = np.divmod(nearest_ixs, gridA.nx)
        nearest_xs, nearest_ys = gridA.to_xy(nearest_is, nearest_js, center=True)

        # Put it all in a dataframe

        dfdict = {'ix': source_ixs, 'landx': source_xs, 'landy': source_ys, 'oceanx': nearest_xs, 'oceany': nearest_ys}
        for k,v in dfdict.items():
            print(k, len(v))
        df = pd.DataFrame(dfdict)

        # Compute distance from land to ocean gridcell
        x = (df.landx - df.oceanx)
        x2 = x*x
        y = (df.landy - df.oceany)
        y2 = y*y
        df['distance'] = (x2+y2).map(np.sqrt)

        # Compute mean distance
        df = df[['ix', 'distance']]
        df = df.groupby('ix').mean().reset_index()

        # Create distance raster
        distanceA1 = np.zeros(gridA.nxy)
        distanceA1[df.ix.to_numpy()] = df.distance.to_numpy()
        distanceA = distanceA1.reshape((gridA.ny, gridA.nx))

        # Save it to GeoTIFF
        os.makedirs(os.path.split(ofname)[0], exist_ok=True)
        gdalutil.write_raster(ofname, gridA, distanceA, 0, type=gdal.GDT_Float32)
        # gdalutil.write_raster('hgt.tif', gridA, wrfdemA, wrfdemA_nodata, type=gdal.GDT_Float32)
                
    return make.Rule(action, [wrf_geo_nc], [ofname])

# --------------------------------------------------------------------------
## TODO: Make this NOT a rule.
def select_sx3_rule(scene_dir, sx3_file, geo_nc, smooth=False):
    """Regrids Lader's SX3 to the scene grid, and selects the nearest neighbor.
    sx3_file:
        Name of the input WRF NetCDF file to use.
        Eg: 555config.syspath('{DATA}/lader/sx3/cfsr_2010_sx3.nc')
                  cfsr: reanalysis
            ccsm, gfdl: climate models
    geo_nc:
        Name of the WRF geometry file that describes input.
        Eg: config.syspath('{DATA}/lader/sx3/geo_southeast.nc')
    """

    scene_args = params.load(scene_dir)
    scene_name = scene_args['name']

    inputs = [sx3_file]
    leaf = os.path.split(sx3_file)[1]
    base = os.path.splitext(leaf)[0]
    outputs = [os.path.join(scene_dir, f'{base}_{scene_name}_select.tif')]

    def action(tdir):
        # Read input from WRF
        gridA = wrfutil.wrf_info(geo_nc)
        sx3A,sx3A_nd = wrfutil.read_raw(sx3_file, 'sx3', fill_holes=True)    # NOTE: All gridcells are expected to have data
        if len(sx3A.shape) == 3:
            sx3A = sx3A[0,:]    # Get rid of Time dimension

        # Construct output grid (and also read the DEM, which might be useful elsewhere)
        gridI, elevI, elevI_nd = gdalutil.read_raster(scene_args['dem_file'])

        # Regrid sx3
        sx3I = gdalutil.regrid(
            sx3A, gridA, float(sx3A_nd),
            gridI, float(sx3A_nd),
            resample_algo=gdalconst.GRA_NearestNeighbour)

        # Write output
        gdalutil.write_raster(outputs[0], gridI, sx3I, sx3A_nd, type=gdal.GDT_Float32)
 
    return make.Rule(action, inputs, outputs)

# ---------------------------------------------------------------------
#def lapse_by_inland_rule(scene_dir, sx3_file, geo_nc):
def lapse_by_distance_from_coast(cdistA):
    """Computes a per-gridcell lapse rate based on distance from coast.
    See for how this curve was eyeballed: distance_lapse.py

    cdistA: array(nyA, nxA)
        Distance from coast (in lo-res grid)
    Returns: [mm /m]
        Lapse rate for sx3 variable
        (in mm snow per m of elevation)
    """
    lr0 = .0923    # Lapse rate [mm / m]
    lr1 = .0373
    dc0 = 90000.    # Distance from coast [m]
    dc1 = 240000.

    lapseA = np.zeros(cdistA.shape)

    # Lapse rate for cells <90km from coast
    lapseA[cdistA < dc0] = lr0

    # Lapse rate for cells between 90 and 240 km from coast
    slope = (lr1-lr0) / (dc1-dc0)
    mask_in = np.logical_and(cdistA >= dc0, cdistA < dc1)
    lapseA[mask_in] = lr0 + slope * (cdistA[mask_in] - dc0)

    # Lapse rate from cells >= 240km from coast
    mask_in = (cdistA >= dc1)
    lapseA[mask_in] = lr1

    return lapseA

#def lapse_sx3_rule(scene_dir, sx3_file, geo_nc, distance_from_coastA_tif):
#    """Regrids Lader's SX3 to the scene grid, and selects the nearest neighbor.
#    sx3_file: (A grid)
#        Name of the input WRF NetCDF file to use.
#        Eg: 555config.syspath('{DATA}/lader/sx3/cfsr_2010_sx3.nc')
#                  cfsr: reanalysis
#            ccsm, gfdl: climate models
#    geo_nc:
#        Name of the WRF geometry file that describes input.
#        Eg: config.syspath('{DATA}/lader/sx3/geo_southeast.nc')
#    distance_from_coastA_tif: (A grid)
#        File containing distance from gridcells
#    """
#
#    scene_args = params.load(scene_dir)
#    scene_name = scene_args['name']
#
#    inputs = [sx3_file, distance_from_coastA_tif]
#    leaf = os.path.split(sx3_file)[1]
#    base = os.path.splitext(leaf)[0]
#    outputs = [os.path.join(scene_dir, f'{base}_{scene_name}_lapse.tif')]
#
#    def action(tdir):


# -----------------------------------------------------------------
def read_sx3_multi(sx3_files):
    sx3A,sx3A_nd = wrfutil.read_raw(sx3_files[0], 'sx3', fill_holes=True, keep_time=True)    # NOTE: All gridcells are expected to have data
    for sx3_file in sx3_files[1:]:
        sx3x,_ = wrfutil.read_raw(sx3_file, 'sx3', fill_holes=True, keep_time=True)
        sx3A = np.maximum(sx3A, sx3x)

    if len(sx3A.shape) == 3:
        sx3A = sx3A[0,:]    # Get rid of Time dimension

    return sx3A,sx3A_nd

def downscale_sx3_with_lapse(sx3_files, geo_nc, distance_from_coastA_tif, dem_tif, ofname):
    """
    sx3_files: (gridA)
        The WRF output files containing sx3 snow variable for many different years.
        We will read all of them and take a max...
    geo_nc: (gridA)
        The WRF output file describing the CRS and geotransform
    distance_from_coastA_tif: (gridA)
        Previously computed distance-from-coast measure (see above)
    dem_tif: (gridI)
        The hi-res DEM for a particular RAMMS scene
    ofname:
        Name of the output file
    """
    # Read input from WRF: Take the max of an entire year range.
    gridA = wrfutil.wrf_info(geo_nc)
    sx3A,sx3A_nd = read_sx3_multi(sx3_files)

    # Construct output grid (and also read the DEM, which might be useful elsewhere)
    gridI, elevI, elevI_nd = gdalutil.read_raster(dem_tif)
    print('elevI_nd = ', elevI_nd)

    # Regrid sx3
    ofname = pathlib.Path(ofname)
    sx3I_tif = ofname.with_name('{}_sx3I.tif'.format(ofname.with_suffix('').parts[-1]))
#    sx3I_tif = os.path.join('sx3I.tif')
#    if os.path.exists(sx3I_tif):
#        _,sx3I,_ = gdalutil.read_raster(sx3I_tif)
#    else:
    if True:
        print('Computing sx3I...')

        # Regrid WRF snow field sx3 to the local grid by resampling
        sx3I = gdalutil.regrid(
            sx3A, gridA, float(sx3A_nd),
            gridI, float(sx3A_nd),
            resample_algo=gdalconst.GRA_NearestNeighbour)

        # Smooth it!
        sigma = (math.fabs(gridA.dy / gridI.dy), math.fabs(gridA.dx / gridI.dx))
        print('sigma ', sigma)
#        kernel = gaussian(sigma, (gridA.dy, gridA.dx))
#        sx3I = scipy.signal.fftconvolve(sx3I, kernel mode='same')    # Assumes no missing values
        sx3I = scipy.ndimage.gaussian_filter(sx3I, sigma)

#        print('Writing smoothed sx3I intermediary file')
#        os.path.makedirs(sx3I_tif.parents[0], exist_ok=True)
#        gdalutil.write_raster(
#            sx3I_tif,
#            gridI, sx3I, sx3A_nd, type=gdal.GDT_Float32)

    # --------------------------------------------------------
    # Read input from distance file
    gridA0, distanceA, distanceA_nd = gdalutil.read_raster(distance_from_coastA_tif)

    # Compute lapse rate based on distance from coast

#    lapseAI_tif = os.path.join(scene_dir, 'lapseAI.tif')
#    if os.path.exists(lapseAI_tif):
#        _,lapseAI,_ = gdalutil.read_raster(lapseAI_tif)
#    else:
    if True:
        print('Computing lapseA...')
        lapseA = lapse_by_distance_from_coast(distanceA)
#        gdalutil.write_raster(
#            os.path.join(scene_dir, 'lapseA.tif'),
#            gridA, lapseA, -1.e30, type=gdal.GDT_Float32)

        print('Computing lapseAI...')
        lapseAI = gdalutil.regrid(
            lapseA, gridA, float(-1.e30),
            gridI, float(-1.e30),
            resample_algo=gdalconst.GRA_NearestNeighbour)
        # Smooth lapse same as snow
        lapseAI = scipy.ndimage.gaussian_filter(lapseAI, sigma)

#        gdalutil.write_raster(
#            lapseAI_tif,
#            gridI, lapseAI, -1.e30, type=gdal.GDT_Float32)

    # Determine "average over A grid" elevation of each gridcell in I
#    elevAI_tif = os.path.join(scene_dir, 'elevAI.tif')
#    if os.path.exists(elevAI_tif):
#        _,elevAI,_ = gdalutil.read_raster(elevAI_tif)
#    else:
    if True:
        print('Computing elevA...')
        elevA = gdalutil.regrid(
            elevI, gridI, float(elevI_nd),
            gridA, float(elevI_nd),
            resample_algo=gdalconst.GRA_Average)
        print('Computing elevAI...')
        elevAI = gdalutil.regrid(
            elevA, gridA, float(elevI_nd),
            gridI, float(elevI_nd),
            resample_algo=gdalconst.GRA_NearestNeighbour)
        # Smooth elevation same as snow
        elevAI = scipy.ndimage.gaussian_filter(elevAI, sigma)

#        gdalutil.write_raster(elevAI_tif, gridI, elevAI, elevI_nd, type=gdal.GDT_Float32)

    # Determine elevation difference used to downscale
#    elevdiffI_tif = os.path.join(scene_dir, 'elevdiffI.tif')
#    if os.path.exists(elevdiffI_tif):
#        _,elevdiffI,_ = gdalutil.read_raster(elevdiffI_tif)
#    else:
    if True:
        # TODO: Mysterious corners of elevAI that should be filled actually have NOVAL.
        # Maybe something funny happening for GRA_Average on small numbers of points?
        mask_out = np.logical_or(elevI == elevI_nd, elevAI == elevI_nd)
        elevdiffI = elevI - elevAI
        elevdiffI[mask_out] = 0
#        gdalutil.write_raster(elevdiffI_tif, gridI, elevdiffI, elevI_nd, type=gdal.GDT_Float32)

    # Adjust sx3I base on lapse rate
    sx3I += lapseAI * elevdiffI
    sx3I[sx3I < 0] = 0

    # --------------------------------------------------------
    # Write output
    print(f'Writing output: {ofname}')
    os.makedirs(os.path.split(ofname)[0], exist_ok=True)
    gdalutil.write_raster(ofname, gridI, sx3I, sx3A_nd, type=gdal.GDT_Float32)


#rule = select_sx3_rule(
#    '/home/efischer/prj/juneau1',
#    '/home/efischer/av/outputs/sx3/ccsm_sx3_1981_2010.nc',
#    '/home/efischer/av/data/lader/sx3/geo_southeast.nc')
#rule.action(None)


# ------------------------------------------------------------------------
#float acsnow(Time, south_north, west_east) ;
#	acsnow:_FillValue = NaNf ;
#	acsnow:FieldType = 104 ;
#	acsnow:MemoryOrder = "XY " ;
#	acsnow:description = "HOURLY ACCUMULATED SNOW" ;
#	acsnow:units = "kg m-2" ;
#	acsnow:stagger = "" ;
#	acsnow:coordinates = "XLONG XLAT XTIME" ;
#	acsnow:projection = "PolarStereographic(stand_lon=-152.0, moad_cen_lat=63.99999237060547, truelat1=64.0, truelat2=None, pole_lat=90.0, pole_lon=0.0)" ;



def downscale_acsnow_with_sclapse(snow_tif, geo_nc, dem_tif, ofname, debug=True, debug_dir=config.HARNESS / 'debug'):
    """Downscale algo for South Central Alaska run (aksc)
    snow_tif: Snow for one return period
        Eg: acsnow_agg3_4km_1940_2023_300.tif
    dem_tif: (gridI)
        The hi-res DEM for a particular RAMMS scene
    ofname:
        Name of the output file
    """
#    debug_dir = config.HARNESS / 'debug'
    os.makedirs(debug_dir, exist_ok=True)

    print('snow_tif ', snow_tif)
    print('dem_tif ', dem_tif)

    # Read input
    gridA,acsnowA,acsnowA_nd = gdalutil.read_raster(snow_tif)
    print('gridA.dx dy ', gridA.dx, gridA.dy)
    # Extend beyond the (4km) shore so ALL 10m land gridcells are covered
    acsnowA = filterutil.extend_raster(acsnowA)
    gdalutil.write_raster(debug_dir / 'acsnowA.tif', gridA, acsnowA, acsnowA_nd, type=gdal.GDT_Float32)

    # Construct output grid (and also read the DEM, which might be useful elsewhere)
    gridI, elevI, elevI_nd = gdalutil.read_raster(dem_tif)
    print('elevI_nd = ', elevI_nd)

    # Regrid acsnow
    ofname = pathlib.Path(ofname)
    acsnowI_tif = ofname.with_name('{}_acsnowI.tif'.format(ofname.with_suffix('').parts[-1]))

    # ======================== LAPSE RATE

    wrfdemgridA,wrfdemA,wrfdemA_nd = read_wrfdem(geo_nc)

#    # Compute local gridded lapse rate on A grid
#    wrfdemgridA,wrfdemA,wrfdemA_nd = wrfutil.read(geo_nc, 'HGT_M', geo_nc)
#    wrfdemA = wrfdemA[0,:,:]    # Eliminate zombie dimension
#
#    # Standardize no North-Up as with all our other data files and tiff
#    print('wrfdemA shape ', wrfdemA.shape)
#    if wrfdemgridA.dy > 0:
#        wrfdemA = np.flipud(wrfdemA)
#        wrfdemgridA = wrfdemgridA.flipud()


#    print('wrfdemgridA dx dy ', wrfdemgridA.dx, wrfdemgridA.dy)
#    print('wrfdemA ', wrfdemA.shape)
#    print('acsnowA ', acsnowA.shape)
#    print('gridA ', gridA.dy, gridA.dx)
#    print('geo_nc ', geo_nc)
    slopeA,lapseA = lapseutil.compute_lapse(wrfdemA, acsnowA, gridA.dx, gridA.dy)
    slope_thresh = 0.004
    slope_mask_in = (np.abs(slopeA) >= slope_thresh)
    mask_out = np.logical_or(lapseA < 0, np.logical_not(slope_mask_in))
    lapseA[mask_out] = np.nan


    gdalutil.write_raster(debug_dir / 'lapseA0.tif', gridA, lapseA, acsnowA_nd, type=gdal.GDT_Float32)
    gdalutil.write_raster(debug_dir / 'slopeA.tif', gridA, slopeA, acsnowA_nd, type=gdal.GDT_Float32)
    gdalutil.write_raster(debug_dir / 'wrfdemA.tif', gridA, wrfdemA, acsnowA_nd, type=gdal.GDT_Float32)


#    lapseA_masked = np.ma.masked_array(lapseA, mask_out)
#    lapseA_filled, converged = gridfill.fill(lapseA_masked, 1, 0, .001)
#    print('converged ' ,converged)
#    print('lapseA type ', type(lapseA_filled))
#    lapseA_final = np.ma.filled(lapseA_filled, np.nan)    # masked --> nan array

     # ------- Expand lapse rate to grid cells it was not able to compute in before.
    if False:
        lapseA_final = lapseA.copy()
        sigma = .25
        while sigma < 8:
            # Blur the image
            lapseAx = filterutil.nanfilter(lapseA, sigma, truncate=2.0)

            # Find the gridcells we will update
            mask_inx = np.logical_and(
                    slope_mask_in,
                    np.logical_and(
                        np.isnan(lapseA_final),
                        np.logical_not(np.isnan(lapseAx))))

            # Update those gridcells
            lapseA_final[mask_inx] = lapseAx[mask_inx]

            # Write output
            # ofname = debug_dir / f'lapseA_{sigma:02.1f}.tif'
            # gdalutil.write_raster(ofname, gridA, lapseA_final, -1000., type=gdal.GDT_Float32)
            # Iterate
            sigma *= 2

        lapseA = lapseA_final
        lapseA[lapseA<0] = 0
        # gdalutil.write_raster(debug_dir / 'lapseA0.tif', gridA, lapseA, acsnowA_nd, type=gdal.GDT_Float32)

    # -------- Obtain a single overall median scaled lapse rate
    lapseA_scaled = lapseA / acsnowA
    gdalutil.write_raster(debug_dir / 'lapseA_scaled.tif', gridA, lapseA_scaled, acsnowA_nd, type=gdal.GDT_Float32)
#    data = lapseA_scaled[np.logical_not(np.isnan(lapseA_scaled))].reshape(-1)
#    lapseA_scaled_median = np.median(lapseA_scaled)
#    print(f'len(data) = {len(data)}, scaled = {lapseA_scaled_median}')
    lapseA_scaled_median = np.nanmedian(lapseA_scaled)

    # -------- Apply the single scaled lapse rate back to acsnow
    # to get a per-gridcell lapse rate
    lapseA = lapseA_scaled_median * acsnowA
    gdalutil.write_raster(debug_dir / 'lapseA.tif', gridA, lapseA, acsnowA_nd, type=gdal.GDT_Float32)

    # ==================================


    if True:
        # Regrid WRF snow field acsnow to the local grid by resampling
        acsnowI = gdalutil.regrid(
            acsnowA, gridA, float(acsnowA_nd),
            gridI, float(acsnowA_nd),
            resample_algo=gdalconst.GRA_NearestNeighbour)

        gdalutil.write_raster(debug_dir / 'acsnowI.tif', gridI, acsnowI, acsnowA_nd, type=gdal.GDT_Float32)

        # Smooth it!
        sigma = (math.fabs(gridA.dy / gridI.dy), math.fabs(gridA.dx / gridI.dx))
        print('sigma ', sigma)
        acsnowI = scipy.ndimage.gaussian_filter(acsnowI, sigma)

        # Move lapse rate onto I grid
        print('Computing lapseAI...')
        lapseAI = gdalutil.regrid(
            lapseA, gridA, float(-1.e30),
            gridI, float(-1.e30),
            resample_algo=gdalconst.GRA_NearestNeighbour)
        # Smooth lapse same as snow
        lapseAI = scipy.ndimage.gaussian_filter(lapseAI, sigma)


        gdalutil.write_raster(debug_dir / 'lapseAI.tif', gridI, lapseAI, acsnowA_nd, type=gdal.GDT_Float32)


    if True:
        print('Computing elevA...')
        elevA = gdalutil.regrid(
            elevI, gridI, float(elevI_nd),
            gridA, float(elevI_nd),
            resample_algo=gdalconst.GRA_Average)
        print('Computing elevAI...')
        elevAI = gdalutil.regrid(
            elevA, gridA, float(elevI_nd),
            gridI, float(elevI_nd),
            resample_algo=gdalconst.GRA_NearestNeighbour)
        # Smooth elevation same as snow
        elevAI = scipy.ndimage.gaussian_filter(elevAI, sigma)

    if True:
        # TODO: Mysterious corners of elevAI that should be filled actually have NOVAL.
        # Maybe something funny happening for GRA_Average on small numbers of points?
        mask_out = np.logical_or(elevI == elevI_nd, elevAI == elevI_nd)
        elevdiffI = elevI - elevAI
        elevdiffI[mask_out] = 0

    # Adjust acsnowI base on lapse rate
    acsnowI += lapseAI * elevdiffI
    acsnowI[acsnowI < 0] = 0

    # --------------------------------------------------------
    # Write output
    print(f'Writing output: {ofname}')
    os.makedirs(os.path.split(ofname)[0], exist_ok=True)
    gdalutil.write_raster(ofname, gridI, acsnowI, acsnowA_nd, type=gdal.GDT_Float32)



# ===============================================================================


def _read_grids(agg3_fname, resI):
    gridW,_,_ = gdalutil.read_raster(agg3_fname, data=False)


    # Hi-res grid: 5m, on WRF CRS
    GT = list(gridW.geotransform)
    GT[1] = resI * np.sign(gridW.geotransform[1])       # dx
    GT[5] = resI * np.sign(gridW.geotransform[5])    # dy
    nxI = int(np.round((gridW.x1 - gridW.x0) / resI))
    nyI = int(np.round((gridW.y1 - gridW.y0) / resI))
    gridI = gisutil.RasterInfo(gridW.wkt, nxI, nyI, GT)

    # ---------- Set up tiles
    # Set up tiles
    index_region = gridW.bounding_box()
    gridD = gisutil.DomainGrid(
        gridW.wkt, index_region, (40000,40000), (4000,4000), round=False)

#    print('============ Grids ', gridW.dy, gridI.dy, gridD.dy)

    return gridW, gridI, gridD

def row_files(agg3_fname, gridD):
    return [downscale_objective_row_fname(agg3_fname, jdom) for jdom in range(gridD.ny)]


def add_downscale_objective(makefile, agg3_fname, resI=10):

    gridW, gridI, gridD = _read_grids(agg3_fname, resI)
    ofnames = row_files(agg3_fname, gridD)

    for jdom,ofname in zip(range(0,gridD.ny), ofnames):
        rule = r_downscale_objective_row(agg3_fname, jdom, ofname, resI=resI)
        makefile.add(rule)

    rule = r_consolidate_objective(agg3_fname, resI=resI)
    makefile.add(rule)


def r_downscale_objective_row(agg3_fname, jdom, ofname, resI=10):
    """Prepares files for a global (full WRF Domain) downscaling objective function.
    agg3_fname:  .tif
        Name of .tif file containing 3-day average snowfall in WRF grid
    """

    gridW, gridI, gridD = _read_grids(agg3_fname, resI)

    def action(tdir):
        # WRF grid (4km)
#        geo_nc = config.HARNESS / 'data/waigl/wrf_era5/04km/invar/geo_em.d02.nc'
#        gridW = wrfutil.wrf_info(geo_nc)

#        gridW, gridI, gridD = _read_grids(agg3_fname, resI)
        marginI = 2    # Two I gridcells on either side of boundary
        # Ratio between grids
        dW_dIi = int(round(gridW.dx / gridI.dx))
        dW_dIj = int(round(gridW.dy / gridI.dy))


        def _linestring(i0, j0, i1, j1):
            iis = np.array([i0,i1])
            jjs = np.array([j0,j1])
            xs,ys = gridI.to_xy(iis,jjs, center=False)
            return (xs, ys)    # Best format to transform later in matplotlib

#            xy0 = gridI.to_xy(i0,j0, center=False)
#            xy1 = gridI.to_xy(i1,j1, center=False)
#            return shapely.LineString([xy0, xy1])

        # ---------- Set up subsets of gridW and gridI on a tile
        if True:
#        for jdom,ofname in zip(range(0,gridD.ny), outputs):
#            if jdom<2:
#                continue    # DEBUG
            rows = list()
#            ofname = pathlib.Path(f'dem_downscale_objective_{jdom:02d}.pik.gz')
            for idom in range(0,gridD.nx):
#                print(f'Tile: {idom},{jdom}')

                gridTW = gridD.sub(idom, jdom, gridW.dx, gridW.dy, margin=True)    # TW = Tile in WRF coordinates
                gridTI = gridD.sub(idom, jdom, gridI.dx, gridI.dy, margin=True)    # TI = Tile in hi-res coordinates

                # Upper-left origin of tile in W indices
                tw0i = int(round((gridTW.x0 - gridW.x0) / gridW.dx))
                tw0j = int(round((gridTW.y0 - gridW.y0) / gridW.dy))
#                tw0j = gridW.ny - int(round((gridTW.y0 - gridW.y0) / gridW.dy))

                ntwi = int(round((gridTW.x1 - gridTW.x0) / gridTW.dx))
                ntwj = int(round((gridTW.y1 - gridTW.y0) / gridTW.dy))

                # Upper-left origin of tile in I indices
 #               ti0i = int(round((gridTI.x0 - gridI.x0) / gridI.dx))
 #               ti0j = gridI.ny - int(round((gridTI.y0 - gridI.y0) / gridI.dy))
                ti0j = tw0j * dW_dIj
                ti0i = tw0i * dW_dIi
  #              print('ti0 ', ti0j, ti0i)
  #              return


        #        ds = gdal.Open(vrt_fname)
        #        band = ds.GetRasterBand(1)
        #        nd = band.GetNoDataValue()
        #        print(nd)
        #        return

                # Extract DEM for this tile (with margin)
                vrt_fname = d_ifsar.ifsar_vrt('DTM')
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
                        segment = _linestring(iW*dW_dIj, jj, (iW+1)*dW_dIj, jj)    # Used to dispaly
                        dix = np.s_[jjii[0]-ti0j:jjii[1]-ti0j, jjii[2]-ti0i:jjii[3]-ti0i]

                        ddd = dem[dix]
#                        print(dix, type(dem), dem.shape, dem[dix].shape)
#                        print('ddd ', ddd.shape, ddd.shape[0]*ddd.shape[1] - np.sum(np.isnan(ddd)))

                        row = (jW, iW, jW+1, iW) + jjii + (segment, dix, dem[dix])
    #                    print(row)
                        rows.append(row)


                        # This gridcell and the cell to the right
                        ii = (iW+1) * dW_dIi    # Bottom row of I cells
                        jjii = (jW*dW_dIj, (jW+1)*dW_dIj, ii-marginI, ii+marginI)
                        segment = _linestring(ii, jW*dW_dIj, ii, (jW+1)*dW_dIj)
                        dix = np.s_[jjii[0]-ti0j:jjii[1]-ti0j, jjii[2]-ti0i:jjii[3]-ti0i]
                        row = (jW, iW, jW, iW+1) + jjii + (segment, dix, dem[dix])
    #                    print(row)
                        rows.append(row)


            # Done with this idom,jdom tile
            df = pd.DataFrame(rows, columns=('jWA', 'iWA', 'jWB', 'iWB', ' j0', 'j1', 'i0', 'i1', 'segment', 'dix', 'dem'))
    #        df.dem.map(print)
    #        x = df.iloc[0].dem
    #        print(x)
    #        print(type(x))
    #        return
#            print('xxxxxxxxxx ', df.dem.map(lambda demx: not np.isnan(demx).all()))
            df = df[df.dem.map(lambda demx: not np.isnan(demx).all())]    # Elimiate null boundaries
            print(df)
            os.makedirs(ofname.parents[0], exist_ok=True)

            tfname = str(ofname) + '.tmp.gz'
            print('Writing to ', tfname)
            df.to_pickle(tfname)

            try:
                os.remove(ofname)
            except FileNotFoundError:
                pass
            os.rename(tfname, ofname)


    return make.Rule(action, [agg3_fname], [ofname])


# ---------------------------------------------------
def downscale_objective_row_fname(agg3_fname, jdom):
    oroot = agg3_fname.parts[-1][:-8]

    return config.HARNESS / 'outputs' / 'lapse' / f'{oroot}_downobj' / f'{oroot}_downobj_{jdom:02d}.pik.gz'

def downscale_objective_fname(agg3_fname):
    oroot = agg3_fname.parts[-1][:-8]
    return config.HARNESS / 'outputs' / 'lapse' / f'{oroot}_downobj.pik.gz'

def lapse_curve_fname(agg3_fname):
    oroot = agg3_fname.parts[-1][:-8]
    return config.HARNESS / 'outputs' / 'lapse' / f'{oroot}_lapsecurve.pik.gz'

def downerr_fnames(agg3_fname):
    oroot = agg3_fname.parts[-1][:-8]
    dir = config.HARNESS / 'outputs' / 'lapse' / 'plot'
    return (dir / f'{oroot}_downerr.pdf', dir / f'{oroot}_downerr_cmap.pdf')

def mean_curve_fname(agg3_fname):
    oroot = agg3_fname.parts[-1][:-8]
    return config.HARNESS / 'outputs' / 'mean' / f'{oroot}_meancurve.pik.gz'

def eval_plot_fname(agg3_fname):
    oroot = agg3_fname.parts[-1][:-4]
    return config.HARNESS / 'outputs' / 'lapse' / f'{oroot}_eval.pdf'

# ---------------------------------------------------



def _pickle_atomic(df, ofname):

    # Write it out atomically
    tfname = str(ofname) + '.tmp.gz'
    df.to_pickle(tfname)

    try:
        os.remove(ofname)
    except FileNotFoundError:
        pass
    os.rename(tfname, ofname)


def r_consolidate_objective(agg3_fname, resI=10):
    ofname = downscale_objective_fname(agg3_fname)
    gridW, gridI, gridD = _read_grids(agg3_fname, resI)
    inputs = row_files(agg3_fname, gridD)

#    inputs = inputs[:4]    # DEBUG

    def action(tdir):
        dfs = [_read(ifname) for ifname in inputs]
        df = pd.concat(dfs)

        _pickle_atomic(df, ofname)

#        # Write it out atomically
#        tfname = str(ofname) + '.tmp.gz'
#        df.to_pickle(tfname)
#
#        try:
#            os.remove(ofname)
#        except FileNotFoundError:
#            pass
#        os.rename(tfname, ofname)
#
#        print(df)


    return make.Rule(action, inputs, [ofname])





def _read(ifname):
    print(f'Reading {ifname}')
    return pd.read_pickle(ifname)

class _Downscale:
    def __init__(self, geo_nc, agg3_fname):
        self.gridW,self.snow,snow_nd = gdalutil.read_raster(agg3_fname, data=True)
        self.snow_nd = snow_nd
        self.snow[self.snow == snow_nd] = np.nan

        _gridW, wrfdemW, wrfdemW_nd = read_wrfdem(geo_nc)
        wrfdemW[wrfdemW==wrfdemW_nd] = np.nan
        self.wrfdemW = wrfdemW

class LinearLapseDownscale(_Downscale):
    def __init__(self, geo_nc, agg3_fname, elev0, elev1, lapse_rate=0):
        super().__init__(self, geo_nc, agg3_fname)
        self.elev0 = elev0
        self.elev1 = elev1
        self.lapse_rate = lapse_rate


    def __call__(self, jW, iW, dem):
        """dem:
            Hi-res DEM of gridcells that overlap
        """
        osnow = np.copy(dem)

        elev0 = self.wrfdemW[jW,iW]
        snow0 = self.snow[jW,iW]

        # Only count on high elevations
        dem2 = np.copy(dem)
        dem2[dem2 < self.elev0] = np.nan
        dem2[dem2 >= self.elev1] = np.nan

        osnow = snow0 + (dem2 - elev0) * self.lapse_rate    # np.array

#        osnow = np.full(dem.shape, np.nan)
#        sel = np.logical_not(np.isnan(dem))
#        osnow[sel] = snow0 - 
        return osnow



# -----------------------------------------------------------------
def _add_boundary_knots(spline):
    """
    Add knots infinitesimally to the left and right.

    Additional intervals are added to have zero 2nd and 3rd derivatives,
    and to maintain the first derivative from whatever boundary condition
    was selected. The spline is modified in place.
    """
    # determine the slope at the left edge
    leftx = spline.x[0]
    lefty = spline(leftx)
    leftslope = spline(leftx, nu=1)

    # add a new breakpoint just to the left and use the
    # known slope to construct the PPoly coefficients.
    leftxnext = np.nextafter(leftx, leftx - 1)
    leftynext = lefty + leftslope*(leftxnext - leftx)
    leftcoeffs = np.array([0, 0, leftslope, leftynext])
    spline.extend(leftcoeffs[..., None], np.r_[leftxnext])

    # repeat with additional knots to the right
    rightx = spline.x[-1]
    righty = spline(rightx)
    rightslope = spline(rightx,nu=1)
    rightxnext = np.nextafter(rightx, rightx + 1)
    rightynext = righty + rightslope * (rightxnext - rightx)
    rightcoeffs = np.array([0, 0, rightslope, rightynext])
    spline.extend(rightcoeffs[..., None], np.r_[rightxnext])


def lapse_curve_fn(df):
    """Creates a callable interpolated lapse curve function, from the dataframe"""
    knots = 0.5 * (df.elev0 + df.elev1).to_numpy()
    lapses = df.lapse_rate.to_numpy()
    spline = scipy.interpolate.CubicSpline(knots, lapses, bc_type='clamped')
    _add_boundary_knots(spline)
    return spline

# -----------------------------------------------------------------


class CurveDownscale(_Downscale):
    """Applies a lapse curve to downscaling"""
    def __init__(self, geo_nc, agg3_fname, lapse_curve_df):
        super().__init__(geo_nc, agg3_fname)
        self.lapse_curve_fn = lapse_curve_fn(lapse_curve_df)    # Vectorized

    def __call__(self, jW, iW, dem):
        """
        jW, iW: np.array or scalar float
            If np.array:
                Same shape as dem, the (i,j) index of each hi-res gridcell in dem
            if scalar float:
                Index of all the hi-res girdcells in dem
        dem:
            Hi-res DEM of gridcells that overlap
        """

        elev0 = self.wrfdemW[jW,iW]
        snow0 = self.snow[jW,iW]
        lapse = self.lapse_curve_fn(dem)
        osnow = snow0 + (dem - elev0) * lapse


#        print(f'CurveDownscale: elev0={elev0}, snow0={snow0}, lapse={lapse}, osnow={osnow}')
        return osnow
        
    
# -----------------------------------------------------------------

class LinearLapseDownscale:
    def __init__(self, geo_nc, agg3_fname, elev0, elev1, lapse_rate=0):
        self.gridW,self.snow,snow_nd = gdalutil.read_raster(agg3_fname, data=True)
        self.snow[self.snow == snow_nd] = np.nan

        _gridW, wrfdemW, wrfdemW_nd = read_wrfdem(geo_nc)
        wrfdemW[wrfdemW==wrfdemW_nd] = np.nan
        self.wrfdemW = wrfdemW
        self.elev0 = elev0
        self.elev1 = elev1
        self.lapse_rate = lapse_rate

    def __call__(self, jW, iW, dem):
        """dem:
            Hi-res DEM of gridcells that overlap
        """
        elev0 = self.wrfdemW[jW,iW]
        snow0 = self.snow[jW,iW]

        # Only count on high elevations
        dem2 = np.copy(dem)
#        dem2[dem2 < 2000] = np.nan
        dem2[dem2 < self.elev0] = np.nan
        dem2[dem2 >= self.elev1] = np.nan

        osnow = snow0 + (dem2 - elev0) * self.lapse_rate    # np.array

#        osnow = np.full(dem.shape, np.nan)
#        sel = np.logical_not(np.isnan(dem))
#        osnow[sel] = snow0 - 
        return osnow



class Objective:
    """Downscaling Objective Function"""
    def __init__(self, geo_nc, downscale_objective_fname):

        self.gridW = wrfutil.wrf_info(geo_nc)

#        self.agg3_fname = agg3_fname
        ifname = downscale_objective_fname
#        iroot = agg3_fname.parts[-1][:-4]
#        ifname = config.HARNESS / 'outputs' / 'downscale_objective' / f'{iroot}.pik.gz'

        print(f'Reading {ifname}')
        df = pd.read_pickle(ifname)

        self.df = df

    def evaluate(self, ds_fn):
        """Returns: Series (column)
            Mean Squared Error (MSE) of each border
        """
        ss = 0    # Sum of square error

        weights = np.full(len(self.df), np.nan)    # Mean squared residual for each edge computed
        mses = np.full(len(self.df), np.nan)    # Mean squared residual for each edge computed
        for ix,tup in enumerate(self.df.itertuples(index=False)):
#            if ix%1000 == 0:
#                print(f'Evaluating Row {ix} of {len(self.df)}')

            # Compensate for extra rows in output that should not be there.
            if (tup.jWA >= self.gridW.ny) or (tup.iWA >= self.gridW.nx) or\
               (tup.jWB >= self.gridW.ny) or (tup.iWB >= self.gridW.nx):
                continue

            snowA = ds_fn(tup.jWA, tup.iWA, tup.dem)
            snowB = ds_fn(tup.jWB, tup.iWB, tup.dem)
            diff = snowB - snowA
            sum2diff = np.nansum(diff * diff)

            # Total elements minus the number of NaNs
#            print(sum2diff)
            weight = diff.size - np.count_nonzero(np.isnan(diff))
            weights[ix] = weight
            mses[ix] = sum2diff / weight
#            print(f'mses[{ix}] = {sum2diff} / {weight} = {mses[ix]}')


        return pd.Series(weights, index=self.df.index), pd.Series(mses, index=self.df.index)

#      jWA  iWA  jWB  iWB      j0  ...     i0     i1                                            segment                                                dix                                                dem
#4298  450  173  451  173  180398  ...  69200  69600  ([-161096.97884354682, -157096.97884354682], [...  (slice(3998, 4002, None), slice(1600, 2000, No...  [[nan, nan, nan, nan, nan, nan, nan, nan, nan,...
#4299  450  173  450  174  180000  ...  69598  69602  ([-157096.97884354682, -157096.97884354682], [...  (slice(3600, 4000, None), slice(1998, 2002, No...  [[nan, nan, nan, nan], [nan, nan, nan, nan], [...
#4301  450  174  450  175  180000  ...  69998  70002  ([-153096.97884354682, -153096.97884354682], [...  (slice(3600, 4000, None), slice(2398, 2402, No...  [[nan, nan, nan, nan], [nan, nan, nan, nan], [...
#4302  450  175  451  175  180398  ...  70000  70400  ([-153096.97884354682, -149096.97884354682], [...  (slice(3998, 4002, None), slice(2400, 2800, No...  [[nan, nan, nan, nan, nan, nan, nan, nan, nan,...

def elevation_bands():
    elev0s = list(np.arange(0,5000,400)) + [10000]
    elevss = list(zip(elev0s[:-1], elev0s[1:]))
    return elevss


def r_lapse_curve(geo_and_data, ofname):
    obj_fnames = [downscale_objective_fname(agg3_fname) for _,agg3_fname in geo_and_data]

#    geo_and_objs = {(geo_nc, downscale_objective_fname(agg3_fname)) for geo_nc,agg3_fname in geo_and_data}

    geo_ncs = sorted(set(geo_nc for geo_nc,_ in geo_and_data))
    agg3_fnames = sorted(set(agg3_fname for _,agg3_fname in geo_and_data))
    inputs =  geo_ncs + sorted(set(obj for obj in obj_fnames)) + agg3_fnames

#    _downscale_objective_fname = downscale_objective_fname(agg3_fname)
#    ofname = lapse_curve_fname(agg3_fname)





    print(len(geo_and_data))
    print(len(obj_fnames))
    for (geo_nc,agg3_fname),obj_fname in zip(geo_and_data, obj_fnames):
        print(geo_nc, agg3_fname, obj_fname)
    return

    def action(tdir):
        geo_and_objs = [(geo_nc, obj_fname) for (geo_nc,_),obj_fname in zip(geo_and_data, obj_fnames)]
        objs = {obj_fname: Objective(geo_nc, obj_fname) for geo_nc,obj_fname in set(geo_and_objs)}

#        objs = [Objective(geo_nc, obj_fname) for geo_nc,obj_fname in geo_and_objs]
#        ds_fns = [LinearLapseDownscale(geo_nc, agg3_fname, elev0, elev1, lapse_rate) for agg3_fname in agg3_fnames]

        def eval_lapse_curve(elev0, elev1):
            def eval_lapse(lapse_rate):
                obj_dss = [
                    (objs[obj_fname], LinearLapseDownscale(geo_nc, agg3_fname, elev0, elev1, lapse_rate))
                    for (geo_nc,agg3_fname),obj_fname in zip(geo_and_data, obj_fnames)]
                tot_weights = 0
                tot_mses = 0

                for obj, ds_fn in obj_dss:
                    weights, mses = obj.evaluate(ds_fn)
                    tot_weights += np.nansum(weights)
                    tot_mses += np.nansum(mses)

                mse = tot_mses / tot_weights
#                mse = np.nansum(mses) / np.nansum(weights)
                return mse
            return eval_lapse

#        elev0s = list(np.arange(0,5000,400)) + [10000]
#        elevss = list(zip(elev0s[:-1], elev0s[1:]))

        rows = list()
        for elev0,elev1 in elevation_bands():
            eval_lapse = eval_lapse_curve(elev0,elev1)

            res = scipy.optimize.minimize_scalar(
                eval_lapse, bounds=(0,0.3), method='bounded', options={'xatol': .001})#xatol=.001)
            rows.append((elev0, elev1, res.success, res.status, res.fun, res.x, res.nit, res.nfev))

        df = pd.DataFrame(rows, columns=('elev0', 'elev1', 'success', 'status', 'err_sumsq', 'lapse_rate', 'nit', 'nfev'))
        _pickle_atomic(df, ofname)

    return make.Rule(action, inputs, [ofname])




def r_alllapse_curve(geo_and_data):
    """Computes a single lapse rate curve for ALL snow files"""

    geo_

#geo_nc, agg3_fname):


    _downscale_objective_fname = downscale_objective_fname(agg3_fname)
    ofname = lapse_curve_fname(agg3_fname)

    def action(tdir):
        obj = Objective(geo_nc, _downscale_objective_fname)

        def eval_lapse_curve(elev0, elev1):
            def eval_lapse(lapse_rate):
                ds_fn = LinearLapseDownscale(geo_nc, agg3_fname, elev0, elev1, lapse_rate)
                weights, mses = obj.evaluate(ds_fn)
                mse = np.nansum(mses) / np.nansum(weights)
                return mse
            return eval_lapse

#        elev0s = list(np.arange(0,5000,400)) + [10000]
#        elevss = list(zip(elev0s[:-1], elev0s[1:]))

        rows = list()
        for elev0,elev1 in elevation_bands():
            eval_lapse = eval_lapse_curve(elev0,elev1)

            res = scipy.optimize.minimize_scalar(
                eval_lapse, bounds=(0,0.3), method='bounded', options={'xatol': .001})#xatol=.001)
            rows.append((elev0, elev1, res.success, res.status, res.fun, res.x, res.nit, res.nfev))

        df = pd.DataFrame(rows, columns=('elev0', 'elev1', 'success', 'status', 'err_sumsq', 'lapse_rate', 'nit', 'nfev'))
        _pickle_atomic(df, ofname)

    return make.Rule(action, [geo_nc, agg3_fname, _downscale_objective_fname], [ofname])








def r_mean_curve(geo_and_data):
    ofname = config.HARNESS / 'outputs' / 'lapse' / f'snowmeans_ec.pik.gz'    # One file for all
    ofname_full = config.HARNESS / 'outputs' / 'lapse' / f'snowmeans_full.pik.gz'

    def action(tdir):

        rows = list()
        rows_full = list()
        for geo_nc, agg3_fname in geo_and_data:
            print('Rmean reading ', agg3_fname)
            name = agg3_fname.parts[-1][:-4]

            _gridW, wrfdemW, wrfdemW_nd = read_wrfdem(geo_nc)
            wrfdemW[wrfdemW==wrfdemW_nd] = np.nan

            gridW,snow,snow_nd = gdalutil.read_raster(agg3_fname, data=True)
            snow[snow == snow_nd] = np.nan

            for elev0,elev1 in elevation_bands():
                snow2 = np.copy(snow)
                snow2[wrfdemW <  elev0] = np.nan
                snow2[wrfdemW >= elev1] = np.nan

                snowmean = np.nanmean(snow2)
                n = np.sum(np.logical_not(np.isnan(snow2)))
                rows.append((name, elev0, elev1, n, snowmean))

            snowmean_full = np.nanmean(snow)
            rows_full.append((name, snowmean_full))

        df = pd.DataFrame(rows, columns=('name', 'elev0', 'elev1', 'n', 'snowmean'))
        _pickle_atomic(df, ofname)

        df = pd.DataFrame(rows_full, columns=('name', 'snowmean'))
        _pickle_atomic(df, ofname_full)

    inputs = list(itertools.chain.from_iterable(geo_and_data))
    return make.Rule(action, inputs, [ofname, ofname_full])

# ------------------------------------------------------------------------

def ij_centers(xxW, yyW, gridW, dem, renormalize_nans=True):
    # Convert (x,y) in gridW's CRS back to real-number (i,j) for gridW
    iiWr,jjWr = gridW.xy_to_ijr(xxW, yyW)

    # Lower and upper bound
    jj0W = np.floor(jjWr).astype('i')
    ii0W = np.floor(iiWr).astype('i')
    jj1W = np.ceil(jjWr).astype('i')
    ii1W = np.ceil(iiWr).astype('i')

    oshape = xxW.shape + (2,2)

    # Indices for the weights (of the four cell centers)
    ojj = np.zeros(oshape, dtype='i')
    ojj[...,0,0] = jj0W
    ojj[...,0,1] = jj0W
    ojj[...,1,0] = jj1W
    ojj[...,1,1] = jj1W

    oii = np.zeros(oshape, dtype='i')
    oii[...,0,0] = ii0W
    oii[...,0,1] = ii1W
    oii[...,1,0] = ii0W
    oii[...,1,1] = ii1W

    # Weights
    # https://en.wikipedia.org/wiki/Bilinear_interpolation
    weights = np.zeros(oshape)
    weights[...,0,0] = (jj1W - jjWr) * (ii1W - iiWr)
    weights[...,0,1] = (jj1W - jjWr) * (iiWr - ii0W)
    weights[...,1,0] = (jjWr - jj0W) * (ii1W - iiWr)
    weights[...,1,1] = (jjWr - jj0W) * (iiWr - ii0W)

    if renormalize_nans:    # Renormalize weights to account for missing cells
        # Zero out weights where gridcell has NaN elevation
        for j3 in range(0,1):
            for i3 in range(0,1):
                weights[...,j3,i3] *= ~np.isnan(dem[ojj[...,j3,i3], oii[...,j3,i3]])

        # Renormalize weights with some zeroed
        suminv = 1. / np.sum(weights, axis=(-2,-1))
        for j3 in range(0,1):
            for i3 in range(0,1):
                weights[...,j3,i3] *= suminv

    return oii, ojj, weights

def _inbounds(iis, ni):
    return all((ii >= 0 and ii < ni) for ii in iis)



def downscale_stations(geo_nc, agg3_fname):

#    _lapse_curve_ifnames = [lapse_curve_fname(agg3_fname) for agg3_fname in agg3_fnames]
    _lapse_curve_ifname = lapse_curve_fname(agg3_fname)
#    gridW = wrfutil.wrf_info(geo_nc)
    gridW, elevW, elevW_nd = read_wrfdem(geo_nc)


#    _downscale_objective_fname = downscale_objective_fname(agg3_fname)
#    obj = Objective(geo_nc, _downscale_objective_fname)
    lapse_curve_df = pd.read_pickle(_lapse_curve_ifname)
    ds_fn = CurveDownscale(geo_nc, agg3_fname, lapse_curve_df)

    df = pd.read_csv(config.HARNESS / 'data/fischer/AKCLIMATE/AKCLIMATE_stations_with_IFSAR_elev_m.csv')
#    df = df[df.station == 'AK9146']    # DEBUG
#    print(df)
#    print(df.columns)

    icrs = pyproj.CRS(4326)    # WGS84
    ocrs = pyproj.CRS(gridW.wkt)
    transformer = pyproj.Transformer.from_crs(icrs, ocrs, always_xy=True)
    xx,yy = transformer.transform(df.lon, df.lat)

    ii, jj = gridW.to_ij(xx, yy)
#    jj = gridW.ny - 1 - jj
    df['ji'] = [(j, i) for j,i in zip(jj,ii)]

    icenters, jcenters, weights = ij_centers(xx, yy, gridW, None, renormalize_nans=False)    # Appended dimension of (2,2)
#    jcenters = gridW.ny - 1 - jcenters

    # Merge last two dimensions: (, 2, 2) --> (, 4)
    icenters = icenters.reshape(*icenters.shape[:-2], -1)
    jcenters = jcenters.reshape(*jcenters.shape[:-2], -1)
    weights = weights.reshape(*weights.shape[:-2], -1)

    df['icenters'] = list(icenters)    # Turns the last dimension of 4 into an array within each Pandas cell
    df['jcenters'] = list(jcenters)
    df['weights'] = list(weights)


    # Downscale the snow fields
    print('agg3_fname ', agg3_fname)
#    gridW, snowW, snowW_nc = gdalutil.read_raster(agg3_fname, data=True)
    snowW = ds_fn.snow


    # Get rid of stations that are out of bounds of our WRF run
    df = df[
        df.jcenters.map(lambda jjs: _inbounds(jjs, snowW.shape[0])) & \
        df.icenters.map(lambda iis: _inbounds(iis, snowW.shape[1]))]

#    df = df[
#        df.icenters.map(lambda iis: all(ii >= 0) for ii in iis)) &
#        df.icenters.map(lambda iis: all(ii < snowW.shape[1]) for ii in iis)) &
#        df.jcenters.map(lambda jjs: all(jj >= 0) for jj in jjs)) &
#        df.jcenters.map(lambda jjs: all(jj < snowW.shape[0]) for jj in jjs))]

    df['snowW'] = df.ji.map(lambda ji: snowW[ji[0], ji[1]])
    df['elevW'] = df.ji.map(lambda ji: elevW[ji[0], ji[1]])

    def _xfn(row):
        return ds_fn(row.ji[0], row.ji[1], row.elev_m)
    df['snowI'] = df.apply(_xfn, axis=1)

    def _dsfn(row):
        snows = [ds_fn(jj,ii, row.elev_m) for jj,ii in zip(row.jcenters, row.icenters)]
        weights = row.weights
#        print('snows ', snows)
#        print('weights ', weights)
        xsum = sum([snow * weight for snow,weight in zip(snows,weights)])
#        print('xsum ', xsum)
        return xsum

    df['snowI4'] = df.apply(_dsfn, axis=1)

#        lambda row: ds_fn(row.ji[0], row.ji[1], row.elev_m))
#lambda ji: ds_fn(ji[0], ji[1], elevW[ji]))

#    df['downscaled_snow'] = df.apply(
#        lambda row: np.sum(snowW[row.jcenters, row.icenters] * row.weights),
#        axis=1)



#    df['snowW'] = df.ji.map(lambda ji: snowW[-ji[0]-1, ji[1]])
#    df['downscaled_snow'] = df.apply(
#        lambda row: np.sum(snowW[-row.jcenters-1, row.icenters] * row.weights),
#        axis=1)
#
#    print(df)
#    print(df.weights)

    return df

# -----------------------------------------------------------------------------
def downscale_acsnow_lapsecurve(snow_tif, lapse_curve_fname, geo_nc, dem_tif, ofname, debug=True, debug_dir=config.HARNESS / 'debug'):
    """Downscale snow using a computed lapse curve.

    snow_tif: Snow for one return period
        Eg: acsnow_agg3_4km_1940_2023_300.tif
    dem_tif: (gridI)
        The hi-res DEM for a particular RAMMS scene
    ofname:
        Name of the output file
    """

    agg3_fname = snow_tif    # Synonym
    gridW, elevW, elevW_nd = read_wrfdem(geo_nc)

    lapse_curve_df = pd.read_pickle(lapse_curve_fname)
    ds_fn = CurveDownscale(geo_nc, agg3_fname, lapse_curve_df)

    gridI, elevI, elevI_nd = gdalutil.read_raster(dem_tif)
    elevI[elevI == elevI_nd] = np.nan
    elevI[elevI == 0] = np.nan
    dem = elevI    # Synonym

    # We need two integer rasters (same shape as elevI)
    # giving the j,i coordinate of each I gridcell
    # (Actually we need the four nearest W gridcells...)


    # j and i index of every 10m gridcell
    jjI,iiI = np.indices(elevI.shape, dtype=np.int32)

    # Convert to x and y in gridI
    xxI,yyI = gridI.to_xy(iiI, jjI, center=True)

    # Re-project to gridW's projection
    # NOTE: Variables ending in W are still shaped on the I grid;
    #       but they are referencing info about the W grid.
    icrs = pyproj.CRS(gridI.wkt)
    ocrs = pyproj.CRS(gridW.wkt)
    transformer = pyproj.Transformer.from_crs(icrs, ocrs, always_xy=True)
    xxW, yyW = transformer.transform(xxI, yyI)

    oii,ojj,weights = ij_centers(xxW, yyW, gridW, dem)
    
    # Repeat elev for use in downscaling and weights
#    elevW4 = np.repeat(elevI[..., np.newaxis, np.newaxis], 2, axis=(-2,-1))
    elevW4 = elevI[..., np.newaxis, np.newaxis].repeat(2,axis=-2).repeat(2,axis=-1)
    snowW4 = ds_fn(ojj, oii, elevW4)

    # Sum snow * weights for final downscaled value.
    snowI = np.nansum(snowW4 * weights, axis=(-2,-1))

    os.makedirs(ofname.parents[0], exist_ok=True)
    gdalutil.write_raster(ofname, gridI, snowI, ds_fn.snow_nd, type=gdal.GDT_Float32)




#
#
#
#
##    print('shapes ', elevI.shape, oshape, ii0W.shape, iiI.shape)
#
#    # (i,j) of nearest cell centers
#    oiiW4 = nearest_iiW4 = np.zeros(oshape, dtype='i')
#    ojjW4 = nearest_jjW4 = np.zeros(oshape, dtype='i')
#
##    print('xxx589xxxx ', oiiW4.shape, oiiW4[...,0].shape, oiiW4[:,:,0].shape)
#
#
#    # Convert cell centers to (x,y)
#    oxxW4, oyyW4 = gridW.to_xy(oiiW4, ojjW4, center=True)
#    delta_xW4 = oxxW4 - np.repeat(xxW[..., np.newaxis], 4, axis=len(oshape)-1)
#    delta_yW4 = oyyW4 - np.repeat(yyW[..., np.newaxis], 4, axis=len(oshape)-1)
##    print('shape2 ', oxxW4.shape, delta_xW4.shape)
##    raise ValueError(34)
#
#    diffW4 = delta_xW4 - delta_yW4
#    distanceW4 = np.sqrt(diffW4 * diffW4)    # Distance from each cell center
#    weightsW4 = distanceW4 / np.sum(distanceW4, axis=len(oshape)-1, keepdims=True)    # Normalize four cell center weights to 1
#
#    # Repeat elev for use in downscaling and weights
#    elevW4 = np.repeat(elevI[..., np.newaxis], 4, axis=len(oshape)-1)
#    snowW4 = ds_fn(ojjW4, oiiW4, elevW4)
#
#    # Sum snow * weights for final downscaled value.
#    snowI = np.sum(snowW4 * weightsW4, axis=len(oshape)-1)
#
#    os.makedirs(ofname.parents[0])
#    gdalutil.write_raster(ofname, gridI, snowI, ds_fn.snow_nd, type=gdal.GDT_Float32)
#
