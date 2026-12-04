import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MOCK_CATALOG, MOCK_MEDIA_ITEMS } from '@core/mocks/mock-data';
import { DownloadRequest, FetchResult } from '@core/models';
import { DEFAULT_DOWNLOAD_SETTINGS } from '@core/mocks/mock-data';
import { HttpApiService } from './http-api.service';

describe('HttpApiService', () => {
  let service: HttpApiService;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting(), HttpApiService],
    });
    service = TestBed.inject(HttpApiService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
  });

  it('posts urls to /api/fetch', () => {
    const mockRes: FetchResult = {
      kind: 'single',
      items: [MOCK_MEDIA_ITEMS[0]],
      catalog: MOCK_CATALOG,
      failed: [],
    };
    let actual: FetchResult | undefined;
    service.fetchInfo(['https://youtube.com/watch?v=1']).subscribe((r) => (actual = r));

    const req = httpMock.expectOne('/api/fetch');
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({ urls: ['https://youtube.com/watch?v=1'] });
    req.flush(mockRes);
    expect(actual).toEqual(mockRes);
  });

  it('posts requests to /api/downloads and control actions to /api/downloads/control', () => {
    const dlReq: DownloadRequest = {
      item: MOCK_MEDIA_ITEMS[0],
      settings: DEFAULT_DOWNLOAD_SETTINGS,
    };
    service.startDownloads([dlReq]).subscribe();
    const startCall = httpMock.expectOne('/api/downloads');
    expect(startCall.request.method).toBe('POST');
    expect(startCall.request.body).toEqual({ requests: [dlReq] });
    startCall.flush(null);

    service.control('pause', ['d1']).subscribe();
    const ctrlCall = httpMock.expectOne('/api/downloads/control');
    expect(ctrlCall.request.method).toBe('POST');
    expect(ctrlCall.request.body).toEqual({ action: 'pause', ids: ['d1'] });
    ctrlCall.flush(null);
  });

  it('queries /api/history with optional q parameter', () => {
    service.history().subscribe();
    const allCall = httpMock.expectOne('/api/history');
    expect(allCall.request.method).toBe('GET');
    allCall.flush([]);

    service.history('rocket').subscribe();
    const filteredCall = httpMock.expectOne('/api/history?q=rocket');
    expect(filteredCall.request.method).toBe('GET');
    filteredCall.flush([]);
  });
});
