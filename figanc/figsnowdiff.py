import pathlib,os
import statistics
import gridfill
import numpy as np
import shapely
import akfigs
import matplotlib.pyplot as plt
import matplotlib.patheffects
import scipy.ndimage

import akramms.experiment.aksc5 as expmod
#import akramms.experiment.aksc5c as expmod
#from akramms.experiment import aksc5

from akramms import downscale_snow,config
from uafgi.util import wrfutil,cartopyutil,cptutil,gdalutil,gisutil

from osgeo import gdal
from akramms.util import resultutil



def read_and_align(path, srs, width, height, GT):

    xres = GT[1]
    yres = GT[5]
    minX = GT[0]
    maxX = minX + (width * xres)
    maxY = GT[3]
    minY = maxY + (height * yres) # GT[5] is usually negative

    ds0 = gdal.Open(path)
    GT0 = list(ds0.GetGeoTransform())
#    print(f'{path}: GT0 = ', GT0)
    print('read_and_algin width height = ', width, height)

    ds1 = gdal.Warp(
        '', ds0, format='MEM',
        xRes=xres, yRes=yres, width=width, height=height, outputBounds=[minX, minY, maxX, maxY],
        dstSRS=srs,
#        resampleAlg='average')
        resampleAlg='nearest')
    return gdalutil.read_ds(ds1)


def main():

    past_tif = config.HARNESS / 'outputs/wrf_era5_agg3/acsnow_agg3_4km_1940_2023_030.tif'
#    fut_tifs = [config.HARNESS / 'outputs/wrf_fut_agg3' / x \
#        for x in ('acsnow_agg3_4km_2039_2068_030.tif', 'acsnow_agg3_4km_2069_2098_030.tif')]
    fut_tifs = [config.HARNESS / 'outputs/wrf_fut_agg3' / 'acsnow_agg3_4km_2070_2099_030.tif']


#    print(past_tif)
#    print(fut_tifs[0])
#    return


    # Regrid to a common grid
    ref_ds = gdal.Open(past_tif)
    GT0 = ref_ds.GetGeoTransform()
    GT = list(GT0)
    GT[1] = np.round(GT[1])    # Round to 2000
    GT[5] = np.round(GT[5])
    factor = 10
    factor_inv = 1.0/factor
    print(f'Dest GT = ', GT)
    align_args = (ref_ds.GetProjection(), ref_ds.RasterXSize*factor, ref_ds.RasterYSize*factor, GT)

  
    print('past GT ', ref_ds.GetGeoTransform())
    past_grid,past_data,past_nd = read_and_align(past_tif, *align_args)
    print('past_data ', past_data.shape)

#    fut_grid,_,fut_nd = gdalutil.read_raster(fut_tifs[0], data=False)
#    print('future GT ', fut_grid.geotransform)

    # Average together the futures
    fut_grid,fut_data,fut_nd = read_and_align(fut_tifs[0], *align_args)
    print('future shapes ', fut_grid.centersy.shape, fut_grid.centersx.shape, fut_data.shape)
#    raise ValueError(17)

    for fut_tif in fut_tifs[1:]:
        _,x_data,_ = read_and_align(fut_tif, *align_args)
        fut_data += x_data
    fut_data *= 1. / len(fut_tifs)


    # Reproject futures onto past


    # ---------------------------------------
    def finish_plot(fig, ax, ofname):
        ofname = pathlib.Path(ofname)
        ax.coastlines(resolution='10m', color='grey', linewidth=0.5)

#        akfigs.plot_cities(ax, 'scalaska',
#            text_kwargs=dict(
#                fontdict = {'size': 7, 'color': 'black', 'fontweight': 'bold'}),
#            marker_kwargs=dict(
#                marker='*', markersize=2, color='black', alpha=0.9))

        # Add graticules
        if True:
            gl = ax.gridlines(draw_labels=True,
                  linewidth=0.3, color='grey', alpha=0.5, x_inline=False, y_inline=False, dms=False, linestyle='-')
            gl.xlabel_style = {'size': 7}
            gl.ylabel_style = {'size': 7}
            gl.ylabels_bottom = False



        with akfigs.TrimmedPdf(ofname) as tname:
            fig.savefig(tname, dpi=300, bbox_inches='tight', pad_inches=0.5)   # Hi-res version; add margin so text is not cut off
        plt.close()
    # ---------------------------------------

    # Set up map to show South Central Alaska
    # Set up map to show South Central Alaska
    map_crs = akfigs.map_crs()
#    mb = shapely.from_wkt('POLYGON ((-74568.1507070947 1607941.62451704,978745.51811548 1636969.95397279,991186.230739369 1048109.55644205,-49686.7254593174 1031521.9396102,-74568.1507070947 1607941.62451704))').bounds    # (minx, miny, maxx, maxy)
#    map_extent = gisutil.Extent(mb[0], mb[2], mb[1], mb[3], order='xxyy') # xmin, xmax, ymin, ymax; ymin in South  (Same as fig04)

    # Modified from anchorage_map_extent
    map_extent = gisutil.Extent(210000-5000, 300000+5000 + 100000, 1200000-5000, 1320000+5000, order='xxyy')    # xmin, xmax, ymin, ymax; ymin in South



    fig,ax = plt.subplots(
        nrows=1,ncols=1,
        subplot_kw={'projection': map_crs},
        figsize=(4,3))
#        figsize=(8.5,3.5))

    ax.set_extent(map_extent.xxyy, map_crs)

    diff_data = fut_data - past_data
    mask_out = np.isnan(diff_data)

    diff_data_masked = np.ma.masked_invalid(diff_data)
    mask = diff_data_masked.mask
    print('xxxxxxxxxxxxx ', diff_data_masked.shape)
    diff_data, converged = gridfill.fill(diff_data_masked, 1, 0, .1)
#    print('xxxxxxxxxxxxx ', diff_data_masked.shape, type(diff_data_masked))
#    diff_data = diff_data_masked.data
#    diff_data[diff_data_masked.mask] = np.nan
    print('xxxxxxxxxxxxx ', diff_data.shape)
    diff_data = scipy.ndimage.gaussian_filter(diff_data, sigma=3)
    diff_data[mask] = np.nan
    print('xxxxxxxxxxxxx ', diff_data.shape)

#    diff_data = fut_data
#    diff_data = -past_data
    print('vmin vmax ', np.nanmin(diff_data), np.nanmax(diff_data))

    cmap,_,_ = cptutil.read_cpt('palettes/seismic.cpt', reverse=False)
    fut_crs = cartopyutil.crs(fut_grid.wkt)

    dem_grid, dem_data, dem_nd = gdalutil.cache_raster(
        'figsnowdiff_dem.tif', lambda: resultutil.read_subraster(
        expmod.gridD, expmod.dir / 'dem',
        f'{expmod.name}_dem_{{idom:03d}}_{{jdom:03d}}.tif',
        map_extent, xRes=60, yRes=60, resampleAlg='cubic'))

    shade = cartopyutil.plot_hillshade(
        ax, dem_data,
        transform=map_crs, extent=map_extent, alpha=1.0)


#    print('diff_data.shape ', diff_data.shape)
#    print('fut_grid.shape ', fut_grid.centersx.shape, fut_grid.centersy.shape)
    pcm = ax.pcolormesh(
        fut_grid.centersx, fut_grid.centersy, diff_data,
        rasterized=True,
        transform=fut_crs, cmap=cmap, vmin=-100, vmax=100, alpha=0.6)


    akfigs.plot_cities(ax, 'anchorage', only={'Anchorage'},
        text_kwargs=dict(
            fontdict = {'size': 7, 'color': 'black', 'fontweight': 'bold',
#            'alpha': 0.8,
            'path_effects': [matplotlib.patheffects.withStroke(linewidth=2, foreground="white")]}),
        marker_kwargs=dict(
            marker='*', markersize=2, color='black', alpha=0.9))

    finish_plot(fig, ax, 'snow_fut-past_sc.pdf')

    # ----------------
    # ---------- The colorbar
    fig,axs = plt.subplots(
        nrows=1,ncols=1,
        figsize=(8.5,2.7))
    cbar_ax = axs
    cbar = fig.colorbar(pcm, ax=cbar_ax, ticks=[-100,0,100])
    cbar.ax.set_yticklabels(['-100', '0 $kg/m^2$', '100'])
    cbar.ax.tick_params(labelsize=8)
    cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

    ofname = pathlib.Path('snow_fut-past_sc_cbar.pdf')
    with akfigs.TrimmedPdf(ofname) as tname:
        fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=300)   # Hi-res version; add margin so text is not cut off


main()
