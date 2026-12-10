import pathlib,os
import random
import statistics
import numpy as np
import shapely
import akfigs
from osgeo import gdal
import matplotlib.pyplot as plt
import matplotlib.collections
import matplotlib.colors
from akramms import d_ifsar

import akramms.experiment.aksc5c as expmod
#import akramms.experiment.aksc5cfut4 as expmod
from akramms import downscale_snow,config
from uafgi.util import wrfutil,cartopyutil,cptutil,gdalutil,gisutil

import pandas as pd



from akramms import downscale_snow


def _len(xs,ys):
    dx = xs[1] - xs[0]
    dy = ys[1] - ys[0]
    return np.sqrt(dx*dx + dy*dy)

# -----------------------------------------------------------------------
def plot_curve_errors(ax, cmap, geo_nc, agg3_fname):

    _downscale_objective_fname = downscale_snow.downscale_objective_fname(agg3_fname)
    _lapse_curve_ifname = downscale_snow.lapse_curve_fname(agg3_fname)
    ofname = downscale_snow.eval_plot_fname(agg3_fname)

    if True:
        gridW = wrfutil.wrf_info(geo_nc)

        obj = downscale_snow.Objective(geo_nc, _downscale_objective_fname)
        lapse_curve_df = pd.read_pickle(_lapse_curve_ifname)
        ds_fn = downscale_snow.CurveDownscale(geo_nc, agg3_fname, lapse_curve_df)
        weights, mses = obj.evaluate(ds_fn)

#        df = lapse_curve_df.copy()
        df = obj.df.copy()
        print(df)
        print(mses)
        df['mse'] = mses
        min_mse = df.mse.min()
        max_mse = df.mse.max()
        print('MSE range ', min_mse, max_mse)

        segments = list()
        mses = list()
        for ix,tup in enumerate(df.itertuples(index=False)):
            xs, ys = tup.segment
            if tup.mse >= 500:
                segments.append(((xs[0], ys[0]), (xs[1], ys[1])))
                mses.append(tup.mse)


        gridW_crs = cartopyutil.crs(gridW.wkt)
        lc = matplotlib.collections.LineCollection(
            segments, cmap=cmap, transform=gridW_crs, linewidths=0.1,
            norm=matplotlib.colors.Normalize(vmin=0, vmax=5000))
        lc.set_array(mses)
        # ---------------------------------

        ax.add_collection(lc)


    return lc


def main():
    dir = pathlib.Path('.')
    os.makedirs(dir, exist_ok=True)

#    # Get the DEM for Anchorage
#    poly = expmod.gridD.poly(idom, jdom)
#    dem_tif = dir/'dem.tif'
#    expmod.extract_dem(poly, dem_tif, resolution=expmod.resolution)


    past_data = config.HARNESS / 'outputs/wrf_era5_agg3'
    geo_nc = config.HARNESS / 'data/waigl/wrf_era5/04km/invar/geo_em.d02.nc'
#    geo_data = past_data / 'acsnow_agg3_4km_1940_2023_030.tif'
    geo_data = past_data / 'acsnow_agg3_4km_1940_2023_010.tif'
    agg3_fname = geo_data


  
    ocurve_errors_pdf = dir / 'curve_errors.pdf'

    gridW = wrfutil.wrf_info(geo_nc)
    gridW_crs = cartopyutil.crs(gridW.wkt)
    print('gridW_crs ', gridW_crs)

    # Set up map to show South Central Alaska
    map_crs = akfigs.map_crs()
#    map_extent = gridW.extent().xxyy
#    print(map_extent)

#    mb = shapely.from_wkt('POLYGON ((-74568.1507070947 1607941.62451704,978745.51811548 1636969.95397279,991186.230739369 1048109.55644205,-49686.7254593174 1031521.9396102,-74568.1507070947 1607941.62451704))').bounds    # (minx, miny, maxx, maxy)
#    map_extent = (mb[0], mb[2], mb[1], mb[3]) # xmin, xmax, ymin, ymax; ymin in South  (Same as fig04)
    map_extent = akfigs.allalaska_map_extent

    # ------------------------------------------
    def start_plot():
        fig,ax = plt.subplots(
            nrows=1,ncols=1,
            subplot_kw={'projection': map_crs},
            figsize=(4,3))
#            figsize=(8.5,3.5))

        print('map_extent is ', map_extent)
        ax.set_extent(map_extent.xxyy, map_crs)
        return fig, ax
    # --------------------------------------------
    def finish_plot(fig, ax, ofname):
        ofname = pathlib.Path(ofname)
        ax.coastlines(resolution='50m', color='grey', linewidth=0.5)

#        akfigs.plot_cities(ax, 'scalaska',
#            text_kwargs=dict(
#                fontdict = {'size': 7, 'color': 'black', 'fontweight': 'bold'}),
#            marker_kwargs=dict(
#                marker='*', markersize=2, color='black', alpha=0.9))

        # Add graticules
        if True:
            gl = ax.gridlines(draw_labels=True,
                  linewidth=0.3, color='grey', alpha=0.5, x_inline=False, y_inline=False, dms=False, linestyle='-')
            gl.xlabel_style = {'size': 9}
            gl.ylabel_style = {'size': 9}
            gl.ylabels_bottom = False



        with akfigs.TrimmedPdf(ofname) as tname:
            fig.savefig(tname, dpi=300, bbox_inches='tight', pad_inches=0.5)   # Hi-res version; add margin so text is not cut off
        plt.close()

    # ==============================================================


    fig,ax = start_plot()



    if False:
        # Extract DEM for this tile (with margin)
        vrt_fname = d_ifsar.ifsar_vrt('DTM')

        options = gdal.WarpOptions(
            format="MEM",
            xRes=1000, yRes=1000, resampleAlg=gdal.GRA_Cubic,
            dstSRS='epsg:3338', outputBounds=map_extent.xyxy)
        dem_ds = gdal.Warp("", vrt_fname, options=options)
        dem_nd = dem_ds.GetRasterBand(1).GetNoDataValue()
        dem = dem_ds.ReadAsArray()
        dem[dem == dem_nd] = np.nan
        dem[dem == 0] = np.nan
        shade = cartopyutil.plot_hillshade(
            ax, dem,
            transform=map_crs, extent=map_extent.extent())
#    else:
#        ax.stock_img()
#        ax.add_wmts('https://nationalmap.gov', layer_name='USGSTopo')    # Firewall breaks this
    print('BB1')


    # Plot the errors
    cmap,_,_ = cptutil.read_cpt('palettes/WhiteBlueGreenYellowRed.cpt')
#    cmap = 'viridis'
    cmap = cptutil.discrete_cmap(10, cmap)
    lcerrs = plot_curve_errors(ax, cmap, geo_nc, agg3_fname)

    finish_plot(fig, ax, ocurve_errors_pdf)




    # ---------- The colorbar
    fig,axs = plt.subplots(
        nrows=1,ncols=1,
        figsize=(8.5,3.5))
    cbar_ax = axs
    cbar = fig.colorbar(lcerrs, ax=cbar_ax)#, ticks=[0,250,500,750])
#    cbar.ax.set_yticklabels(['0 kg/m^2', '250', '500', '750'])
    cbar.ax.tick_params(labelsize=12)
    cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

    ofname = dir / 'curve_errors_cbar.pdf'
    with akfigs.TrimmedPdf(ofname) as tname:
        fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=200)   # Hi-res version; add margin so text is not cut off


    # -------------------------


main()
